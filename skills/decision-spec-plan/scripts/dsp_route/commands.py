# SPDX-License-Identifier: MIT
"""The `git`, `gh` and `glab` commands a Bash tool call runs.

Read as bash reads it (shell_cmd.py), with a word-by-word fallback for text the reader
cannot follow.
"""

import functools
import os
import pathlib
import re
import shlex
import stat
from collections.abc import Callable, Iterator, Sequence
from typing import NamedTuple, cast

import shell_cmd

from . import argflow, common
from .common import SKILL_DIR, parse_json
from .spawns import AWK_PIPES, SPAWNS, UNREADABLE, BodyReading, classify

# Git commands that make a commit: one made before the agent re-reads a ruling skips it
# (F59).
COMMITTING = {"commit", "merge", "cherry-pick", "revert", "am", "pull", "rebase"}
# The config keys that pull in more config (`include.path`, `includeIf.<cond>.path`)
# or define an alias, and the variables that pass git config through the environment.
CONFIG_INDIRECT = ("alias.", "include.", "includeif.")
CONFIG_VARS = re.compile(r"(?<![\w$])GIT_CONFIG_(?:PARAMETERS|COUNT|KEY_\d+)=")
# `git config`'s read actions, the options that only shape a read (those in
# CONFIG_VALUED take a value), and the subcommands that write (_config_writes).
CONFIG_READS = {"--get", "--get-all", "--get-regexp", "--list", "-l"}
CONFIG_MODIFIERS = {
    "--show-origin",
    "--show-scope",
    "--name-only",
    "-z",
    "--null",
    "--global",
    "--local",
    "--system",
    "--worktree",
}
CONFIG_VALUED = {"-f", "--file", "--type", "--default"}
CONFIG_WRITE_SUBCOMMANDS = {"set", "unset", "rename-section", "remove-section", "edit"}
# Tools that publish to a package registry or an image registry, with the verbs that do:
# what they send cannot be taken back, and one lead published five immutable packages on
# a bare "go" (F81). A verb counts anywhere in the command's words, and so does `--push`
# (`docker buildx build --push`) or a computed word (outward.py); a false match only
# asks.
PUBLISHERS = {
    "gradle": {"publish"},
    "gradlew": {"publish"},
    "skopeo": {"copy"},
    "crane": {"push", "copy"},
    "npm": {"publish"},
    "pnpm": {"publish"},
    "yarn": {"publish"},
    "bun": {"publish"},
    "deno": {"publish"},
    "vsce": {"publish"},
    "cargo": {"publish"},
    "twine": {"upload"},
    "poetry": {"publish"},
    "uv": {"publish"},
    "flit": {"publish"},
    "hatch": {"publish"},
    "gem": {"push"},
    "dotnet": {"push"},
    "nuget": {"push"},
    "mvn": {"deploy"},
    "docker": {"push"},
    "podman": {"push"},
    "helm": {"push"},
    "dart": {"publish"},
    "flutter": {"publish"},
    "pod": {"push"},
    "mix": {"hex.publish"},
    "cabal": {"upload"},
    "stack": {"upload"},
    "conan": {"upload"},
    # release automation that publishes by a verb
    "changeset": {"publish"},
    "lerna": {"publish"},
    "goreleaser": {"release"},
}
# Release tools that publish on any run (outward.py: O2).
RELEASERS = frozenset({"semantic-release", "release-it"})
# HTTP clients: a write to a host that is not loopback is outward (outward.py: O4).
HTTP_TOOLS = frozenset({"curl", "wget", "http", "https", "httpie", "xh", "xhs"})
# The variables that send an HTTP client's requests through a proxy, which may be past
# loopback (outward.py: O4); a no-proxy setting is not read.
PROXY_VARS = (
    *("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"),
    *("ALL_PROXY", "all_proxy"),
)
# The variables a forge CLI reads for the host or repository it acts on
FORGE_VARS = {"gh": ("GH_HOST", "GH_REPO"), "glab": ("GITLAB_HOST", "GITLAB_URI")}
# With tri, the programs that run no command their arguments name: none of their words
# is searched for one (`echo npm publish` was held as a publish). Never a wrapper,
# shell, interpreter, task runner, `xargs`, `find`, `watch` or `timeout`; `rg --pre X`
# runs X on each file, so X is read as a command (_pre). ag and ack run a pager.
DATA_ONLY = frozenset(
    {"echo", "printf", "grep", "egrep", "fgrep", "rg", "test", "["}
    | {"true", "false", ":"}
)
# Filters an outward step's output may be piped through: they read only their stdin or
# the files they name, write only their stdout, and run no program. The push guard's
# lone push and the grant reader's granted step both read this one set.
PIPE_FILTERS: frozenset[str] = frozenset({"tail", "head", "grep", "rg", "cat", "wc"})
# The options whose value a program runs as a command (_pre): on each file it searches,
# for its host name, as its pager or to ask for a password. ag, ack and wget take a
# long option by any prefix of its name, rg only by the whole name.
PROGRAM_OPTIONS = {
    "rg": ("--pre", "--hostname-bin"),
    "ag": ("--pager",),
    "ack": ("--pager",),
    "wget": ("--use-askpass",),
}
# The variables that name a file of options a search program or an HTTP client reads,
# or the directory it looks for one in, or its pager: set for one (_set), K4 (a curl,
# wget or httpie config may make any request a write). A file it finds by itself is
# not read.
SEARCH_ENV = {
    "rg": ("RIPGREP_CONFIG_PATH",),
    "ack": ("ACKRC", "ACK_OPTIONS", "ACK_PAGER", "ACK_PAGER_COLOR"),
    "curl": ("CURL_HOME", "XDG_CONFIG_HOME", "HOME"),
    "wget": ("WGETRC", "SYSTEM_WGETRC", "HOME"),
    **dict.fromkeys(
        ("http", "https", "httpie"), ("HTTPIE_CONFIG_DIR", "XDG_CONFIG_HOME", "HOME")
    ),
    **dict.fromkeys(("xh", "xhs"), ("XH_CONFIG_DIR", "XDG_CONFIG_HOME", "HOME")),
}
# The programs that run a command their words name, by the subcommands that do (none:
# every run), a package runner's or a container's: a computed word after one may name
# any program, K3 (_launched). A literal name runs that program's own code, which the
# check does not classify, as it does not any installed tool's.
LAUNCHERS: dict[str, tuple[str, ...]] = {
    "npx": (),
    "bunx": (),
    "uvx": (),
    "npm": ("exec", "x"),
    "pnpm": ("exec", "dlx"),
    "yarn": ("exec", "dlx"),
    "bun": ("x",),
    "uv": ("tool",),
    "pipx": ("run",),
    "docker": ("run", "exec"),
    "podman": ("run", "exec"),
    "kubectl": ("run", "exec"),
}
# Each launcher's options that take the next word (or `=`) as a value that names no
# program: only there, after the launch point, is a computed word a value (_launched).
# `--entrypoint`, `-c`/`--call` and the like name the program, so are none of these.
_CONTAINER_VALUED = frozenset(
    [
        "-e",
        "--env",
        "--env-file",
        "-v",
        "--volume",
        "--mount",
        "-w",
        "--workdir",
        "-u",
        "--user",
        "--name",
        "-p",
        "--publish",
        "--network",
        "--net",
        "-l",
        "--label",
        "--label-file",
        "--platform",
        "-h",
        "--hostname",
        "--add-host",
        "--device",
        "--cap-add",
        "--cap-drop",
        "--restart",
        "--log-driver",
        "--log-opt",
        "--pull",
        "--shm-size",
        "--tmpfs",
        "--ulimit",
        "--gpus",
        "--ipc",
        "--pid",
        "--security-opt",
        "--stop-signal",
        "--runtime",
        "--dns",
        "--expose",
        "--cpus",
        "-m",
        "--memory",
        "--cidfile",
        "--detach-keys",
        "--volumes-from",
        "-a",
        "--attach",
        "--group-add",
        "--ip",
        "--mac-address",
    ]
)
LAUNCH_VALUED = {
    "docker": _CONTAINER_VALUED,
    "podman": _CONTAINER_VALUED,
    "kubectl": frozenset(
        [
            "-n",
            "--namespace",
            "-c",
            "--container",
            "--context",
            "--cluster",
            "--kubeconfig",
            "--image",
            "--env",
            "--port",
            "-l",
            "--labels",
            "--restart",
            "--image-pull-policy",
            "--request-timeout",
            "-s",
            "--server",
            "--user",
            "--as",
        ]
    ),
    **dict.fromkeys(
        ("npx", "npm"), frozenset({"-p", "--package", "-w", "--workspace"})
    ),
    "pnpm": frozenset({"--package", "--filter", "-C", "--dir"}),
    "yarn": frozenset({"-p", "--package", "--cwd"}),
    **dict.fromkeys(("bunx", "bun"), frozenset({"-p", "--package"})),
    **dict.fromkeys(
        ("uvx", "uv"),
        frozenset(
            [
                "--from",
                "--with",
                "--python",
                "-p",
                "--index-url",
                "--extra-index-url",
                "--index",
                "--directory",
                "--project",
            ]
        ),
    ),
    "pipx": frozenset({"--spec", "--python", "--pip-args", "--index-url"}),
}
# How many words that are neither options nor their values a launcher reads after its
# launch point before the program's words start (_launched), 1 where not named: the
# program itself, or docker's image or container. kubectl reads its options past the
# pod's name up to the program, `uv tool` its `run` first.
LAUNCH_ARGS = {"kubectl": 2, "uv": 2}
# The launchers whose computed subcommand may be the one that launches: K3
# (_launched). A package manager's is read as its publish verb (outward.py: O2).
LAUNCH_SUBCOMMANDS = frozenset({"docker", "podman", "kubectl", "pipx"})
# How many script files deep a command's scripts are read.
SCRIPT_DEPTH = 3
# The hosts' command-line tools: `glab`'s review notes are held like `gh`'s (F104).
HOSTS = ("gh", "glab")
# How many words after a `git`, `gh`, `glab` or publisher's word text_commands reads.
TEXT_WORDS = 40
# Commands that run the command after their options (`xargs -I{} bash -c '…'`), with
# the options that take the next word as their value; find runs one after each
# FIND_RUNS word. The reader unwraps neither, so a shell or `eval` they run is read
# here. sudo, doas, su, ssh, `uv run`, watch and parallel are read by their own grammar
# (shell_cmd.runs).
RUNNERS = {
    "xargs": {"-I", "-n", "-L", "-P", "-s", "-d", "-E", "-a"},
}
FIND_RUNS = {"-exec", "-execdir", "-ok", "-okdir"}
# The runners that run their command again, once per input or interval (_repeats).
REPEATERS = frozenset({"xargs", "watch", "parallel"})
# The interpreters whose program the reader reads: a file's text word by word, a body
# (`-c`, `-e`) by what it starts (spawns.classify): nothing when it starts no process,
# the lines of the spawn calls it reads, else word by word and K7 (SPAWNS).
INTERPRETERS = re.compile(r"(?:python|pypy)(?:[23](?:\.\d+)?)?|nodejs|node|perl|ruby")
# A Python interpreter whose body may print text that names a command and run: its
# command word, the options it may carry before `-c` or `-`, and each redirect it may
# carry as (operator, descriptor, target); anything else on the line reads the body
# word by word (_lone).
LONE_PYTHON = re.compile(r"python(?:3(?:\.\d+)?)?")
LONE_OPTIONS = frozenset({"-I", "-E", "-s", "-S", "-B", "-u", "-q"})
LONE_REDIRECTS = frozenset(
    {(">&", "2", "1"), (">", "2", "/dev/null"), (">", None, "/dev/null")}
    | {("<", None, "/dev/null")}
)
# What a method call's name follows (`sh.` in `sh.gh(`), dropped for a second word read
METHOD_OWNER = re.compile(r"[\w.]*\w\.(?=\w+\s*\()")
# The variables each interpreter reads the directories it looks for a module in from,
# before its own (`PYTHONPATH=./ev python3 -m mod` runs `./ev/mod.py`).
MODULE_PATHS = {
    "python": ("PYTHONPATH",),
    "node": ("NODE_PATH",),
    "perl": ("PERL5LIB", "PERLLIB"),
    "ruby": ("RUBYLIB",),
}
# The variables an interpreter reads options or code from, which the reader does not
# model (`PERL5OPT=-MEvil perl -e 1` loads Evil.pm, `PYTHONWARNINGS=::m.C` imports m,
# `LUA_INIT` runs first, `PHPRC` names an ini that may prepend a file): set for one,
# its program is K4.
INJECTS = {
    "python": (
        "PYTHONSTARTUP",
        "PYTHONHOME",
        "PYTHONINSPECT",
        "PYTHONWARNINGS",
        "PYTHONUSERBASE",
    ),
    "node": ("NODE_OPTIONS",),
    "perl": ("PERL5OPT",),
    "ruby": ("RUBYOPT",),
    "lua": ("LUA_INIT", "LUA_INIT_5_1", "LUA_INIT_5_2", "LUA_INIT_5_3", "LUA_INIT_5_4"),
    "php": ("PHPRC", "PHP_INI_SCAN_DIR"),
}
# The modules Python's site imports at start-up from any directory on its path.
SITE_MODULES = ("sitecustomize", "usercustomize")
# make's variables that change the shell its recipes run in or the files it reads,
# from its command line (the first three MAKE_UNREAD refuses in a Makefile too) or,
# MAKE_ENV_VARS, its environment: K4.
MAKE_ENV_VARS = ("MAKEFLAGS", "MFLAGS", "MAKEFILES", "GNUMAKEFLAGS")
MAKE_UNREAD_VARS = frozenset(
    {"SHELL", ".SHELLFLAGS", ".RECIPEPREFIX", ".ONESHELL", *MAKE_ENV_VARS}
)
# A package manager's variables, which set any of its options (`npm_config_script_
# shell`), and node's: set for one, K4. `npm_config_ignore_scripts` is read instead.
PM_ENV = re.compile(
    r"(?:(?:npm_config_|NPM_CONFIG_)(?!(?:ignore_scripts|IGNORE_SCRIPTS)\b)"
    r"|YARN_|PNPM_|BUN_)\w*|NODE_OPTIONS"
)
PM_IGNORE_SCRIPTS = ("npm_config_ignore_scripts", "NPM_CONFIG_IGNORE_SCRIPTS")
# The files a package manager reads its configuration from, beside package.json: one
# the line writes is K6, its text unread.
PM_CONFIGS = (".npmrc", ".yarnrc", ".yarnrc.yml", "bunfig.toml")
# The scripts an install runs from the package's own package.json, in npm's order.
LIFECYCLE = (
    "preinstall",
    "install",
    "postinstall",
    "prepublish",
    "preprepare",
    "prepare",
    "postprepare",
)
# Each package manager's subcommands that install the package, running LIFECYCLE
# ("" for none: a bare `yarn`); npm's INSTALL_TESTS run its `test` script after.
INSTALL_TESTS = frozenset(
    ["install-test", "it", "install-ci-test", "cit", "clean-install-test", "sit"]
)
INSTALLS = {
    "npm": frozenset(
        [
            "install",
            "i",
            "in",
            "ins",
            "inst",
            "insta",
            "instal",
            "isnt",
            "isnta",
            "isntal",
            "isntall",
            "add",
            "ci",
            "clean-install",
            "ic",
            "install-clean",
            "isntall-clean",
        ]
    )
    | INSTALL_TESTS,
    "pnpm": frozenset({"install", "i"}),
    "yarn": frozenset({"install", ""}),
    "bun": frozenset({"install", "i"}),
}
# git's variables whose value is a command git runs, read as its config keys' are.
GIT_RUN_VARS = (
    "GIT_EDITOR",
    "GIT_SEQUENCE_EDITOR",
    "GIT_PAGER",
    "GIT_SSH_COMMAND",
    "GIT_SSH",
    "GIT_ASKPASS",
    "GIT_EXTERNAL_DIFF",
    "GIT_PROXY_COMMAND",
    "EDITOR",
    "VISUAL",
    "PAGER",
    "SSH_ASKPASS",
)
# git's variables naming where it reads config or runs code from: set for one, K4.
GIT_UNREAD_VARS = (
    "GIT_EXEC_PATH",
    "GIT_CONFIG_GLOBAL",
    "GIT_CONFIG_SYSTEM",
    "GIT_CONFIG",
    "GIT_TEMPLATE_DIR",
)
# Programs outside INTERPRETERS whose words may hold a program text or name a program
# file, each read by its option table (INLINE_OPTIONS, _pwsh).
AWKS = frozenset({"awk", "gawk", "mawk", "nawk"})
# awk's options whose file is its program, in place of the first other word; an
# include (`-i`) is read beside it, a loaded extension (AWK_LOADS) is not readable.
AWK_PROGRAMS = frozenset({"-f", "-E", "--file", "--exec"})
AWK_LOADS = frozenset({"-l", "--load"})
# What in a pwsh body runs a command it builds (`Invoke-Expression`, `& $x`): K7, as an
# awk pipe (AWK_PIPES) is.
PWSH_RUNS = re.compile(r"invoke-|start-process|\biex\b|&\s*[$({\[]", re.IGNORECASE)
# php's `-d` keys that run nothing (`-d auto_prepend_file=x` runs x): any other, K4.
PHP_DATA_INI = frozenset(
    {"memory_limit", "display_errors", "display_startup_errors", "error_reporting"}
    | {"max_execution_time", "date.timezone", "html_errors", "log_errors"}
)
# The skill's own scripts: their source names `git push`, and the skill owns what they
# run, so they are not word-read (the gate runner's command is read instead).
SKILL_SCRIPTS = (SKILL_DIR / "scripts").resolve()
# git `-c` keys whose value is a command git runs (`core.pager=less`), read as a shell
# line, and the keys that run nothing. Any other key (an include, a filter, a hooks
# path, `help.autocorrect` running a corrected subcommand, `init.templateDir`
# installing hooks) may make git run what the reader does not see.
GIT_RUN_KEYS = re.compile(
    r"core\.(?:pager|editor|sshcommand|fsmonitor|askpass)|sequence\.editor"
    r"|pager\.[^.]+|diff\.external|gpg\.(?:[^.]+\.)?program|credential\.helper"
)
GIT_DATA_KEYS = re.compile(
    r"(?:user|color|advice|safe|i18n|column|status|log|format|blame|grep"
    r"|pull|push|fetch|rebase|merge|commit|tag|branch|checkout|clone|gc|maintenance"
    r"|http|feature|index|pack|transfer|versionsort|worktree|protocol)\.[^.]+"
    r"|protocol\.[^.]+\.allow|color\.[^.]+\.[^.]+"
    r"|core\.(?:quotepath|autocrlf|safecrlf|filemode|abbrev|longpaths|symlinks"
    r"|ignorecase|eol|whitespace|precomposeunicode|untrackedcache|preloadindex"
    r"|sharedrepository|logallrefupdates|excludesfile|attributesfile|compression"
    r"|bigfilethreshold|commentchar|commentstring|checkstat|trustctime)"
    r"|diff\.(?:noprefix|renames|algorithm|context|colormoved|mnemonicprefix"
    r"|relative|indentheuristic|submodule|ignoresubmodules)"
)


class _Interp(NamedTuple):
    """How an interpreter's options name the program it runs (_program).

    flags, the options that take no value; valued, those that take one (joined `-Wx`
    or the next word); joined, those whose value is only the rest of their word
    (`-i.bak`); bodies, those whose value is the program (`-c`, `-e`); modules, those
    that load a module by name (`-m`, `-r`); ends, those after which the words are the
    program's; idle, those that run nothing; grouped, whether one-letter options group
    (`-Bc`). Any other option is K4: the reader does not know what it runs.
    """

    flags: frozenset[str]
    valued: frozenset[str] = frozenset()
    joined: frozenset[str] = frozenset()
    bodies: frozenset[str] = frozenset()
    modules: frozenset[str] = frozenset()
    ends: frozenset[str] = frozenset()
    idle: frozenset[str] = frozenset()
    grouped: bool = True


def _opts(text: str) -> frozenset[str]:
    """Return the options a blank-separated text names."""
    return frozenset(text.split())


INTERPRETER_OPTIONS = {
    "python": _Interp(
        _opts("-b -B -d -E -i -I -O -P -q -s -S -u -v -x"),
        valued=_opts("-W -X --check-hash-based-pycs"),
        bodies=_opts("-c"),
        modules=_opts("-m"),
        ends=_opts("-c -m"),
        idle=_opts("-h -? -V --help --version --help-env --help-xoptions --help-all"),
    ),
    "node": _Interp(
        _opts(
            "--no-warnings --enable-source-maps --trace-warnings --trace-uncaught "
            "--no-deprecation --trace-deprecation --throw-deprecation "
            "--experimental-strip-types --preserve-symlinks"
        ),
        valued=_opts(
            "--input-type --max-old-space-size --stack-size --unhandled-rejections "
            "--conditions -C --title"
        ),
        bodies=_opts("-e --eval -p --print"),
        modules=_opts("-r --require --import --loader --experimental-loader"),
        ends=_opts("-e --eval -p --print"),
        idle=_opts("-v --version -h --help -c --check"),
        grouped=False,
    ),
    "perl": _Interp(
        _opts("-a -c -f -n -p -s -S -t -T -u -U -w -W -X"),
        valued=_opts("-I"),
        joined=_opts("-0 -C -d -D -F -i -l -x"),
        bodies=_opts("-e -E"),
        modules=_opts("-M -m"),
        idle=_opts("-v -V -h"),
    ),
    "ruby": _Interp(
        _opts("-a -c -d -l -n -p -s -S -v -w -y -U --verbose --disable-gems --jit"),
        valued=_opts("-I -E -F --encoding --disable --enable"),
        joined=_opts("-0 -i -K -T -W -x"),
        bodies=_opts("-e"),
        modules=_opts("-r"),
        idle=_opts("-h --help --version --copyright"),
    ),
}


class _Opts(NamedTuple):
    """A program's options outside INTERPRETERS, as _options reads them.

    flags, those that take no value; maybe, those whose value is only the rest of
    their word (`-d[file]`, `--lint[=v]`); valued, those that take one (the rest of
    their word, `--opt=v` or the next word) and run nothing; bodies, those whose value
    is a program text; files, those whose value names a program file; idle, those
    that run nothing; families, the flags of one shape (deno's `--allow-read=.`); long,
    the option whose value is a long option's name (awk's `-W exec`). Any other
    option is K4: the reader does not know what it runs.
    """

    flags: frozenset[str]
    maybe: frozenset[str] = frozenset()
    valued: frozenset[str] = frozenset()
    bodies: frozenset[str] = frozenset()
    files: frozenset[str] = frozenset()
    idle: frozenset[str] = frozenset()
    families: re.Pattern[str] | None = None
    long: str = ""


DENO_RUN = _Opts(
    _opts(
        "-A --allow-all -q --quiet -r --reload --no-check --no-config --no-lock "
        "--no-remote --no-npm --no-prompt --cached-only --frozen --watch "
        "--no-clear-screen --inspect --inspect-brk --inspect-wait"
    ),
    maybe=_opts(
        "--check --lock --node-modules-dir --vendor --env-file --env --reload "
        "--inspect --inspect-brk --inspect-wait --watch --frozen"
    ),
    valued=_opts(
        "-c --config --import-map --cert --location --seed --v8-flags --ext "
        "--conditions -L --log-level --watch-exclude"
    ),
    files=_opts("--preload"),
    idle=_opts("-h --help"),
    families=re.compile(
        r"--(?:allow|deny)-[a-z-]+(?:=.*)?|--unstable(?:-[a-z-]+)?|-[ENPRSW](?:=.*)?"
    ),
)
# `coverage run`'s options: the program after them runs as Python's (`-m`, a module),
# read so (_covered); an option off them is K4, and so is `--rcfile`: its config may
# import plugins (`[run] plugins`), and so may the COVERAGE_ENV files and the
# COVERAGE_CONFIGS one the line writes (K6).
COVERAGE_RUN = _Opts(
    _opts("-a --append --branch -L --pylib -p --parallel-mode --timid -m --module"),
    valued=_opts(
        "--concurrency --context --data-file --debug --include --omit "
        "--source --save-signal --core"
    ),
    idle=_opts("-h --help"),
)
COVERAGE_ENV = ("COVERAGE_RCFILE", "COVERAGE_PROCESS_START")
COVERAGE_CONFIGS = (".coveragerc", "setup.cfg", "tox.ini", "pyproject.toml")
INLINE_OPTIONS = {
    "awk": _Opts(
        _opts(
            "-b -c -g -k -M -n -N -O -P -r -s -S -t -I --characters-as-bytes "
            "--traditional --gen-pot --csv --bignum --non-decimal-data "
            "--use-lc-numeric --optimize --posix --re-interval --no-optimize "
            "--sandbox --lint-old --trace"
        ),
        maybe=_opts("-d -D -L -o -p --dump-variables --debug --lint --pretty-print")
        | _opts("--profile"),
        valued=_opts("-F -v --field-separator --assign"),
        bodies=_opts("-e --source"),
        files=_opts("-f -E -i -l --file --exec --include --load"),
        idle=_opts("-h -V -C --help --usage --version --copyright"),
        long="-W",
    ),
    "php": _Opts(
        _opts("-a -C -e -H -n -q --interactive --no-chdir --profile-info --hide-args")
        | _opts("--no-php-ini"),
        valued=_opts("-d --define"),
        bodies=_opts("-r -B -R -E --run --process-begin --process-code --process-end"),
        files=_opts("-f -F --file --process-file"),
        idle=_opts(
            "-h -i -l -m -s -v -w --help --info --lint --modules --syntax-highlight "
            "--strip --version --ini --rf --rc --re --rz --ri"
        ),
    ),
    # `-l name` loads a module from lua's path, which the reader does not follow: K4
    "lua": _Opts(_opts("-E -W -i"), bodies=_opts("-e"), idle=_opts("-v")),
    "deno": _Opts(
        _opts("-q --quiet --unstable"),
        valued=_opts("-L --log-level"),
        idle=_opts("-h --help -V --version"),
    ),
    "deno run": DENO_RUN,
    "deno eval": DENO_RUN._replace(flags=DENO_RUN.flags | _opts("-p --print")),
    "bun": _Opts(
        _opts(
            "-b --bun --watch --hot --smol --silent --no-install -i --prefer-offline "
            "--prefer-latest --no-clear-screen --if-present --no-env-file "
            "--no-macros --no-deprecation --throw-deprecation --expose-gc"
        ),
        maybe=_opts("--inspect --inspect-wait --inspect-brk --install"),
        valued=_opts("--cwd --env-file --tsconfig-override -d --define --conditions"),
        bodies=_opts("-e --eval -p --print"),
        files=_opts("-r --preload --require --import"),
        idle=_opts("-h --help -v --version --revision"),
    ),
}
# A positional word deno or bun runs as a program file, not a subcommand or script.
SCRIPT_FILE = re.compile(r".*/.*|.*\.[cm]?[jt]sx?")
# pwsh's parameters (any unique prefix, `-Name:value` or `/Name`): their kind and the
# aliases that are no prefix. A body takes the rest of the words, as does a first
# word that names no parameter; a file the next word.
PWSH_PARAMETERS = {
    "command": ("body", ("c",)),
    "encodedcommand": ("encoded", ("e", "ec")),
    "file": ("file", ("f",)),
    "noprofile": ("flag", ("nop",)),
    "nologo": ("flag", ()),
    "noninteractive": ("flag", ("noni",)),
    "noexit": ("flag", ("noe",)),
    "noprofileloadtime": ("flag", ()),
    "login": ("flag", ("l",)),
    "mta": ("flag", ()),
    "sta": ("flag", ()),
    "interactive": ("flag", ("i",)),
    "executionpolicy": ("valued", ("ex", "ep")),
    "inputformat": ("valued", ("inp", "if")),
    "outputformat": ("valued", ("o", "of")),
    "windowstyle": ("valued", ("w",)),
    "workingdirectory": ("away", ("wd",)),
    "configurationname": ("valued", ("config",)),
    "custompipename": ("valued", ()),
    "settingsfile": ("valued", ("settings",)),
    "encodedarguments": ("valued", ("ea",)),
    "version": ("idle", ("v",)),
    "help": ("idle", ("h", "?")),
}
# bun's own subcommands, which run no package script of that name: K4, unread.
BUN_COMMANDS = _opts(
    "test x repl exec install i add a remove rm update outdated audit link unlink "
    "publish patch patch-commit pm info why build init create c upgrade "
    "completions discord help feedback getcompletes"
)
# GNU make's options (its manual's Options Summary), as _make_args reads them: flags;
# those that take a value; those whose value is only the rest of their word, or for
# `-j`/`-l` a number after them; those that run nothing. Any other (`--eval`) is K4.
MAKE_FLAGS = _opts(
    "-b -m -B -d -e -i -k -L -n -p -q -r -R -s -S -t -w --always-make "
    "--environment-overrides --ignore-errors --keep-going --check-symlink-times "
    "--just-print --dry-run --recon --print-data-base --question --no-builtin-rules "
    "--no-builtin-variables --silent --quiet --no-silent --no-keep-going --stop "
    "--touch --trace --print-directory --no-print-directory --warn-undefined-variables"
)
MAKE_VALUED = _opts(
    "-C -f -I -o -W --directory --file --makefile --include-dir --old-file "
    "--assume-old --what-if --new-file --assume-new --jobserver-auth --jobserver-style"
)
MAKE_MAYBE = _opts(
    "-j -l -O --jobs --load-average --max-load --output-sync --debug --shuffle"
)
MAKE_IDLE = _opts("-h -v --help --version")
# A Makefile line the reader cannot isolate entries in: a conditional or a `define`,
# a loaded object, a rule made at run time (`$(eval …)`) or a file written by a
# function, recipes run by another shell or prefix. The file is then word-read whole.
MAKE_UNREAD = re.compile(
    r"^\s*(?:(?:override|export|private)\s+)*"
    r"(?:(?:ifn?eq|ifn?def|else|endif|define|endef|-?load)\b"
    r"|(?:SHELL|\.SHELLFLAGS|\.RECIPEPREFIX)\s*[:+?!]*=)"
    r"|\$[({](?:eval|file|guile)\s",
    re.MULTILINE,
)
# A Makefile variable assignment: the name, its operator, the value.
MAKE_ASSIGN = re.compile(
    r"(?:(override|export|private)\s+)*([^\s:#=]+)\s*(:::=|::=|:=|\+=|\?=|!=|=)(.*)",
    re.DOTALL,
)
# What a make expansion the reader cannot fill becomes in a recipe it walks: a computed
# word no assignment of the recipe fills.
MAKE_COMPUTED = "${1}"


class _Pm(NamedTuple):
    """How a package manager's words name a package script it runs (_pm_form).

    runs, the subcommands that take a script's name (`npm run <s>`); named, those that
    run the script of their own name (`npm t` runs `test`); bare, whether a first word
    that names a script runs it (`pnpm <s>`); flags and valued, the options known, the
    second taking a value; changing, the options and subcommands that change where or
    how a script runs (a workspace, its shell): K4; dirs, the valued options naming
    the directory package.json is looked for from (from it up, or exact: there only).
    """

    runs: frozenset[str]
    named: dict[str, str]
    bare: bool
    flags: frozenset[str]
    valued: frozenset[str]
    changing: frozenset[str]
    dirs: frozenset[str]
    exact: bool = False


PACKAGE_MANAGERS = {
    "npm": _Pm(
        _opts("run run-script rum urn"),
        {"test": "test", "tst": "test", "t": "test"}
        | {"start": "start", "stop": "stop", "restart": "restart"},
        bare=False,
        flags=_opts(
            "-s --silent -q --quiet -d -dd -ddd --verbose --if-present "
            "--ignore-scripts --no-ignore-scripts --foreground-scripts --color "
            "--no-color --json -y --yes "
            "--no-audit --no-fund --no-update-notifier --progress --no-progress"
        ),
        valued=_opts(
            "--prefix --loglevel --registry --tag --cache --scope --otp -w --workspace "
            "--script-shell --userconfig --globalconfig --node-options"
        ),
        changing=_opts(
            "-w --workspace -ws --workspaces --include-workspace-root --script-shell "
            "--userconfig --globalconfig --node-options -g --global"
        ),
        dirs=_opts("--prefix"),
        exact=True,
    ),
    "pnpm": _Pm(
        _opts("run run-script"),
        {"test": "test", "t": "test", "tst": "test", "start": "start"},
        bare=True,
        flags=_opts(
            "-s --silent --if-present --stream --parallel --use-stderr "
            "--aggregate-output --color --no-color --reporter-hide-prefix"
        ),
        valued=_opts(
            "-C --dir --reporter --loglevel --workspace-concurrency -F --filter "
            "--filter-prod --script-shell --node-options --resume-from"
        ),
        changing=_opts(
            "-F --filter --filter-prod -r --recursive -w --workspace-root "
            "--shell-emulator --script-shell --node-options --resume-from"
        ),
        dirs=_opts("-C --dir"),
    ),
    "yarn": _Pm(
        _opts("run"),
        {},
        bare=True,
        flags=_opts("-s --silent --verbose --no-progress --non-interactive --offline"),
        valued=_opts(
            "--cwd --mutex --network-timeout --cache-folder --modules-folder "
            "--use-yarnrc"
        ),
        changing=_opts("-T --top-level --use-yarnrc workspace workspaces"),
        dirs=_opts("--cwd"),
    ),
}


class Body(shell_cmd.Cmd):
    """A computed `eval` or shell `-c` body: it may run any command (outward.py)."""

    loose: bool = True


class Unknown(NamedTuple):
    """A part of a command the reader cannot read: its class, its words, how deep.

    kind is K1 (a script it cannot open), K2 (a shell fed a program's output), K3 (a
    computed name or body), K8 (the line it fails on) or another class of outward.py's
    REASONS; deep, whether a K1 script lies past SCRIPT_DEPTH; flat, a K8 line's
    shell_cmd.flat_texts when it is nested too deep to read, else empty; readings,
    whether it is read flat for holding too many readings instead; line_at, the offset
    in the Bash line of the line's own command it was read from, None when not known.
    """

    kind: str
    part: str
    deep: bool = False
    flat: tuple[str, ...] = ()
    readings: bool = False
    line_at: int | None = None


class Reading(NamedTuple):
    """The commands a Bash line runs, and each part of it the reader cannot read."""

    cmds: list[shell_cmd.Cmd]
    unknown: list[Unknown]


class _Writes(NamedTuple):
    """What the parts of a tri reading may write besides the names in _Text.written.

    targets, each redirect target (_Target); writers, each part the walk has passed
    that may write any file (_may_write); runs, each part that ran a script read from
    disk; order, each run (False) and writer (True) in walk order with where it runs in
    the line; where, the place of each part being walked, the line's own last; blind,
    each part walked that may set a variable the reader cannot name (`source`, `printf
    -v`, `export "$V=x"`), after which an interpreter's or runner's variables are
    unknown (_value); walked, the id of each part the walk has reached; later, each
    run a later part's target may write if a loop runs it again (_repeats); named, each
    part passed that may write only the names it holds (_names_written); covered, the
    text, part and program name of each body read as starting no process or only the
    calls it reads (_body_reading), word-read after all unless its interpreter is the
    whole line (_unseen). Shared like written.
    """

    targets: list["_Target"]
    writers: list[str]
    runs: list[str]
    order: list[tuple[str, bool, shell_cmd.At]]
    where: list[shell_cmd.At]
    blind: list[str]
    walked: set[int]
    later: list[str]
    named: list[tuple[str, frozenset[str]]]
    covered: list[tuple[str, str, str, shell_cmd.Cmd]]


class _Target(NamedTuple):
    """A redirect target: the words of the part that writes it, its path, and where.

    words told by the part they are (_own), never by their text; path None where the
    reader cannot name the file: computed, a glob, after a `cd`; at, where the part
    runs in the line (shell_cmd.At); part, the part's event, which the walk reaches
    before every part after it (_Writes.walked).
    """

    words: list[shell_cmd.Word]
    path: str | None
    at: shell_cmd.At
    part: shell_cmd.Cmd | shell_cmd.Opaque


class _Text(NamedTuple):
    """A command being read, its script depth, and the scripts the reading writes.

    written, each script name the command or a script it runs may write (_writes):
    the static text written, or None when the reader cannot say; shared by every
    script the reading reads, so a script's write reaches the commands after it;
    writes, what else it may write (_Writes); fills, each name a static assignment of
    the command sets: how many do, and each value one gives it (_assign); unfilled,
    each name the line also sets to a value the reader cannot name (_unnamed, a
    `source`); attrs, the declared attribute a later assignment of a name follows
    (_attrs); bodies, the function-body commands and proof steps the reading may
    still spend (argflow.filled_calls, argflow.runs_argument), shared by every script
    it reads. With tri, a part the reader cannot read is named as its class
    (read_line), and a script or name it cannot open is no longer word-read.
    """

    command: str
    depth: int
    written: dict[str, str | None]
    writes: _Writes
    fills: dict[str, tuple[int, list[tuple[str, ...]]]]
    unfilled: set[str]
    attrs: dict[str, frozenset[str]]
    bodies: list[int]
    tri: bool = False


def _basename(text: str) -> str:
    """Return the last `/`-separated part of text, as os.path.basename does."""
    return text.rpartition("/")[2]


def program_name(text: str) -> str:
    """Return the program a command word names: its basename, a trailing `.exe` off.

    `/usr/bin/gh` and `gh.exe` run the same tool as `gh`, and are held as it is.
    """
    return _basename(text).removesuffix(".exe")


def _home(text: str) -> str:
    """Return text with a leading `~` read as a home; an unknown user's stays as is."""
    if not text.startswith("~"):
        return text
    try:
        return str(pathlib.Path(text).expanduser())
    except RuntimeError:
        return text


def _read(command: str, *, deep: bool = False) -> list[shell_cmd.Event] | None:
    """Return the command's events; None if unreadable.

    deep: a command nested deeper than the reader recurses raises RecursionError.
    """
    try:
        return shell_cmd.events(command)
    except RecursionError:
        if deep:
            raise
        return None
    except Exception:  # noqa: BLE001 — unreadable text falls back to the text check
        return None


def _writes(command: str) -> dict[str, str | None]:
    """Return each file name the command may write: the text it writes, or None.

    A `>`, `>|` or `>>` of stdout from a static `echo` or `printf`, or from a lone `cat`
    fed a heredoc or here-string that does not expand, writes that text (each such
    write in command order; an append's after the file's own, APPENDED); any other
    redirect, and any word of a command that may write a
    file it names (`cp`, `curl -o`, `sed -i`, `dd of=`, a program the reader does not
    know), writes text the reader cannot say. A quoted string is read only where a
    shell runs it (_bodies): a commit message naming `check.sh` writes nothing.
    """
    texts: dict[str, list[str] | None] = {}

    def add(name: str, text: str | None) -> None:
        if not name:
            return
        known = texts.get(name, [])
        texts[name] = None if text is None or known is None else [*known, text]

    for s in shell_cmd.simple_commands(command):
        if s.quoted:
            continue
        for body in _bodies(s.words):
            for name, text in _writes(body).items():
                add(name, text)
        for name, text in _redirected(s):
            add(name, text)
        for w in _named(s.words):
            for path in {w.text, w.text.rpartition("=")[2]} if w.static else ():
                add(_basename(path.partition("?")[0]), None)
    return {n: None if t is None else "\n".join(t) for n, t in texts.items()}


def _redirected(s: shell_cmd.Simple) -> list[tuple[str, str | None]]:
    """Return each file a simple command's redirects write: its name and text, or None.

    A computed target names no file the reader can match.
    """
    printed = _stdout(s.words, s.redirects)
    out: list[tuple[str, str | None]] = []
    for op, target in s.redirects:
        writes = op in shell_cmd.OUTPUTS or op == "<>"
        if not target.static or not (
            writes or (op == ">&" and not re.fullmatch(r"\d+-?|-", target.text))
        ):
            continue
        text = printed if op in (">", ">|", ">>") and op.fd in (None, "1") else None
        if text is not None and op == ">>":
            text = APPENDED + text
        out.append((_basename(target.text), text))
    return out


# Where an append's text (`>>`) lands: after the file's own text, which _written puts
# in its place; a NUL a static text prints only adds the file's text to the reading.
APPENDED = "\0"


def _targets(
    found: Sequence[shell_cmd.Event],
    cwd: str | None,
    at: shell_cmd.At,
    *,
    text: str | None = None,
) -> list[_Target]:
    """Return each redirect target of the events found, as _Writes.targets holds them.

    Each with the part that writes it (_Target), placed below at, where the text found
    runs. A path is named from cwd only before the events' first `cd`, `pushd` or
    `popd`, whose directory a subshell may undo. Given the text found (one no part of
    which runs twice, _lines), after each `cd` as the walk reads it, a subshell's
    undone at its close, none after a `pushd`, `popd` or a sourced file; and a target
    filled by a static assignment of the text (_always) made before it. A device
    (DEVICES) is no script. A `tee`'s files are targets too (_tee_files).
    """
    out: list[_Target] = []
    frames: list[_Frame] = [(cwd, {})]
    for kind, e in found:
        frames = _framed(kind, e, frames, text)
        here, env = frames[-1]
        if e is None:
            continue
        files = _tee_files(e) if isinstance(e, shell_cmd.Cmd) else None
        for op, target in [*e.redirects, *((">", w) for w in files or ())]:
            if not (
                op in shell_cmd.OUTPUTS
                or op == "<>"
                or (op == ">&" and not re.fullmatch(r"\d+-?|-", target.text))
            ):
                continue
            filled = text is not None and _sets(target, text) == 1
            value = target.text if target.static else None
            value = target.expand(env) if filled and value is None else value
            named = value is not None and not re.search(r"[*?\[]", value)
            path = _located(value, here) if named and value is not None else None
            if path is None or not DEVICES.fullmatch(os.path.normpath(path)):
                out.append(_Target(_own(e), path, (*at, *e.at), e))
    return out


# A shell's directory and the static values its text assigned, as _targets reads them.
_Frame = tuple[str | None, dict[str, str]]


def _framed(
    kind: str,
    e: shell_cmd.Cmd | shell_cmd.Opaque | None,
    frames: list[_Frame],
    text: str | None,
) -> list[_Frame]:
    """Return the shells' frames after event e (_targets); without text, as before.

    Without text a `cd`, `pushd` or `popd` leaves every later target unnamed. With
    it a subshell opens a copy and its close drops it, a `cd` moves as the walk reads
    it, a sourced file leaves neither known, and a bare assignment sets a static value
    the text always makes (_always), any other unsets it.
    """
    here, env = frames[-1]
    if text is None:
        moved = isinstance(e, shell_cmd.Cmd) and e.name in ("cd", "pushd", "popd")
        return [(None, {})] if moved else frames
    if e is None:
        return [*frames, (here, dict(env))] if kind == "open" else frames[:-1] or frames
    if isinstance(e, shell_cmd.Cmd) and e.name in ("cd", "pushd", "popd"):
        return [*frames[:-1], (_dir_after(e, here), env)]
    if isinstance(e, shell_cmd.Opaque) and e.sourced:
        return [*frames[:-1], (None, {})]
    if isinstance(e, shell_cmd.Cmd) and not e.words:
        for n, v in e.assigns:
            if v.static and _always(n, text):
                env[n] = v.text
            else:
                _ = env.pop(n, None)
    return frames


def _always(name: str, text: str) -> bool:
    """Return whether text assigns name as a command of its own that always runs.

    At the text's start or after a `;` or newline, with no list operator, pipe, group,
    substitution or compound command before it, which could skip it or run it apart.
    """
    m = re.search(rf"(?:^|[;\n])[ \t]*{re.escape(name)}=", text)
    keywords = r"\b(?:if|then|else|elif|case|do|while|until|for|select|function)\b"
    return m is not None and not re.search(
        rf"[|&(){{}}`]|\$\(|{keywords}", text[: m.start()]
    )


# The devices a redirect may write that hold no script: any other path under /dev/
# names a file (`/dev/shm/x`, `/dev/../tmp/x`).
DEVICES = re.compile(r"/dev/(?:null|stdout|stderr|tty|fd/\d+)")
# tee's options: it writes only the files its other words name.
TEE_FLAGS = re.compile(r"-[aip]+|--(?:append|ignore-interrupts|output-error(?:=\w+)?)")


def _tee_files(c: shell_cmd.Cmd) -> list[shell_cmd.Word] | None:
    """Return the files a `tee` writes, as a `>` writes its target (_targets).

    None for any other command, and for a computed word or an option off TEE_FLAGS:
    such a `tee` may write any file (_may_write).
    """
    if c.name != "tee" or not all(w.static for w in c.words):
        return None
    files: list[shell_cmd.Word] = []
    for k, w in enumerate(c.words[1:], 1):
        if w.text == "--":
            return files + c.words[k + 1 :]
        if w.text == "-" or not w.text.startswith("-"):
            files.append(w)
        elif not TEE_FLAGS.fullmatch(w.text):
            return None
    return files


def _own(e: shell_cmd.Cmd | shell_cmd.Opaque) -> list[shell_cmd.Word]:
    """Return the words a part runs, the same objects in every event read from them."""
    if isinstance(e, shell_cmd.Cmd):
        return e.words
    return [*([e.script] if e.script is not None else []), *e.words]


def _located(text: str, here: str | None) -> str | None:
    """Return the path a file word names from here, None when the reader cannot say."""
    path = pathlib.Path(_home(text))
    if not path.is_absolute():
        if not here:
            return None
        path = pathlib.Path(here) / path
    return str(path)


def _stdout(
    words: Sequence[shell_cmd.Word],
    redirects: Sequence[tuple[shell_cmd.Redirect, shell_cmd.Word]],
) -> str | None:
    """Return the static text a simple command writes on stdout, None when unknown.

    A static `echo` or `printf`, or a lone `cat` fed one heredoc or here-string that
    does not expand, past its wrappers.
    """
    found = [e for _, e in shell_cmd.command_events(list(words)) if e is not None]
    cmd = found[0] if len(found) == 1 else None
    if not isinstance(cmd, shell_cmd.Cmd) or not cmd.words:
        return None
    if cmd.argv in (["cat"], ["cat", "-"]):
        stdin = [(r, w) for r, w in redirects if r.stdin]
        fed = shell_cmd.fed_script(stdin, None, text=True)
        return fed if isinstance(fed, str) else None
    if cmd.name not in ("echo", "printf"):
        return None
    fed = shell_cmd.fed_script([], cmd.words, text=True)
    return fed if isinstance(fed, str) else None


def _bodies(words: Sequence[shell_cmd.Word]) -> list[str]:
    """Return the static shell text a simple command runs here, besides its words.

    Each shell's `-c` string wherever its words name one (`sudo bash -c '…'`), a static
    `eval`'s words, and a runner's line on this host (`su -c '…'`; ssh's runs away).
    """
    words = list(words)
    while words and words[0].text in shell_cmd.KEYWORDS:
        words = words[1:]
    out: list[str] = []
    ran = shell_cmd.runs(words)
    if ran and ran.line is not None and ran.line.static and ran.program != "ssh":
        out.append(ran.line.text)
    if words and words[0].text == "eval" and all(w.static for w in words):
        out.append(" ".join(w.text for w in words[1:]))
    at = [_shell_body(words, i) for i in range(len(words))]
    return out + [words[j].text for j in at if j is not None and words[j].static]


# Programs that write no file their words name (`chmod +x p.sh && ./p.sh`), and git's
# subcommands that write none: a script only they name is not written.
NO_WRITE = frozenset(
    {"cat", "cd", "chgrp", "chmod", "chown", "cmp", "diff", "echo", "file", "grep"}
    | {"head", "ls", "printf", "rg", "shellcheck", "stat", "tail", "test", "[", "wc"}
)
GIT_NO_WRITE = frozenset(
    {"add", "blame", "commit", "diff", "grep", "log", "ls-files", "show", "status"}
    | {"cat-file", "fetch", "ls-tree", "rev-list", "rev-parse"}
)
# Of GIT_NO_WRITE, the options that make git run a program the line does not show:
# the one fetch runs for the remote end (through a shell), cat-file's textconv and
# filter drivers, under any prefix git takes (shell_cmd.git_long).
GIT_NO_WRITE_RUNS = {
    "fetch": ("--upload-pack",),
    "cat-file": ("--textconv", "--filters"),
}
# With tri, the commands known to write no file: a script run after any other command
# may hold text that command wrote (_may_write). Shell builtins that set the shell's
# own state, and the tools that only remove, make a directory or an empty temporary
# file, or print a name or a date; READS_ONLY, filters with no option that writes a
# file, and FILTERS' rules for those with one (_filter_writes); git's GIT_NO_WRITE
# subcommands without an `--output` word or a GIT_NO_WRITE_RUNS option (fetch writes
# only under `.git`).
WRITES_NONE = frozenset(
    {":", "[", "cd", "chmod", "echo", "export", "ls", "popd", "printf", "pushd"}
    | {"set", "test", "true", "unset"}
    | {"basename", "date", "dirname", "mkdir", "mktemp", "rm", "rmdir"}
)
READS_ONLY = frozenset(
    {"cat", "column", "cut", "diff", "expand", "fold", "grep", "head", "jq", "nl"}
    | {"rg", "tac", "tail", "tr", "unexpand", "wc"}
)
# The filters a word may make write: `sort -o f`, `uniq in out`, `sed -i` or a sed
# script's `w`/`e` command (one the reader cannot see, from `-f` or computed, too).
FILTERS = frozenset({"sed", "sort", "uniq"})
# Each filter's short options that take a value, the next word when not attached.
FILTER_VALUES = {"sort": "kSTt", "uniq": "fsw", "sed": "efl"}
# Each filter's long options, from its `--help` (GNU coreutils 9.4, sed 4.9): those that
# take a value, the next word when not attached (`--skip-fields 2`); those that take
# none or only an attached one; and those that write a file or run a program. getopt
# takes any unique prefix of one (`--co=x` is `--compress-program=x`).
FILTER_LONGS: dict[str, tuple[frozenset[str], frozenset[str], frozenset[str]]] = {
    "sort": (
        frozenset(
            {"batch-size", "buffer-size", "compress-program", "field-separator"}
            | {"files0-from", "key", "output", "parallel", "random-source", "sort"}
            | {"temporary-directory"}
        ),
        frozenset(
            {"check", "debug", "dictionary-order", "general-numeric-sort", "help"}
            | {"human-numeric-sort", "ignore-case", "ignore-leading-blanks"}
            | {"ignore-nonprinting", "merge", "month-sort", "numeric-sort"}
            | {"random-sort", "reverse", "stable", "unique", "version"}
            | {"version-sort", "zero-terminated"}
        ),
        frozenset({"output", "compress-program"}),
    ),
    "uniq": (
        frozenset({"check-chars", "skip-chars", "skip-fields"}),
        frozenset(
            {"all-repeated", "count", "group", "help", "ignore-case", "repeated"}
            | {"unique", "version", "zero-terminated"}
        ),
        frozenset(),
    ),
    "sed": (
        frozenset({"expression", "file", "line-length"}),
        frozenset(
            {"debug", "follow-symlinks", "help", "in-place", "null-data", "posix"}
            | {"quiet", "regexp-extended", "sandbox", "separate", "silent"}
            | {"unbuffered", "version", "zero-terminated"}
        ),
        frozenset({"file", "in-place"}),
    ),
}


def _named(words: Sequence[shell_cmd.Word]) -> list[shell_cmd.Word]:
    """Return the words of a simple command that may name a file it writes.

    Every word after the program, past keywords, wrappers and runners; none of a
    NO_WRITE program or a GIT_NO_WRITE git subcommand. A shell's script word is the
    script it runs, not one it writes; the arguments after it the script may write.
    """
    words = list(words)
    while words and words[0].text in shell_cmd.KEYWORDS:
        words = words[1:]
    if (ran := shell_cmd.runs(words)) is not None:
        return _named(ran.words)
    out: list[shell_cmd.Word] = []
    for _, e in shell_cmd.command_events(words) if words else []:
        if isinstance(e, shell_cmd.Opaque):
            at = [k for k, w in enumerate(words) if w is e.script]
            out += words[at[0] + 1 :] if at else []
        elif isinstance(e, shell_cmd.Cmd) and e.words and e.name not in NO_WRITE:
            git = shell_cmd.git_args(e)
            out += [] if git and git[1] in GIT_NO_WRITE else _args(e)
    return out


def _args(c: shell_cmd.Cmd) -> list[shell_cmd.Word]:
    """Return the words after c's program that may name a file it writes.

    An interpreter's own program is the one it runs, not one it writes: the words
    after it, and each word of a static body (`open("p.sh", "w")`); awk's, php's or
    pwsh's (_inline) the same, `coverage run`'s as Python's (its own options may name
    its data file); make's `-f` files are the ones it reads; the gate runner's words
    after `--` are the command it runs, read where it runs (_gate). Its program named
    by absolute path only: _args has no directory to resolve a relative one from.
    """
    if c.name in ("make", "gmake"):
        read = {id(w) for w in _make_args(c.words[1:]).files}
        return [w for w in c.words[1:] if id(w) not in read]
    python, start, _ = _coverage_run(c)
    if python is not None:
        return [*c.words[2:start], *_args(python)]
    spec = _interpreter(c.name)
    if spec is None:
        got = _inline(c)
        bodies, files = got.bodies, got.files
        own = {id(w) for w in [*bodies, *files, *got.taken]}
        said = [t for w in bodies if w and w.static for t in _split(w.text)]
        rest = [w for w in c.words[1:] if id(w) not in own]
        return [*map(shell_cmd.literal, said), *rest]
    p = _program(spec, c.words)
    said = [t for w in p.bodies if w.static for t in _split(w.text)]
    rest = c.words[p.end :]
    if (
        p.file is not None
        and p.file.static
        and _basename(p.file.text) == "gate.py"
        and _skill_script(p.file.text, None)
    ):
        cut = next((k for k, w in enumerate(rest) if w.static and w.text == "--"), None)
        rest = rest if cut is None else rest[:cut]
    return [*map(shell_cmd.literal, said), *rest]


def _filter_writes(c: shell_cmd.Cmd) -> bool:
    """Return whether a filter (FILTERS) may write a file, by its words.

    sort's `-o`/`--output` (or `--compress-program`, a program it runs); uniq's second
    operand; sed's `-i`/`--in-place`, a script from `-f`/`--file`, or a script that is
    computed or holds a `w`, `W` or `e` anywhere (its write and execute commands). A
    computed option may be any of them, and so may a word bash may make several or
    another (_spread) that could start with `-`; one anywhere is no known single
    operand, so uniq's or sed's script's may be any.
    """
    operands: list[shell_cmd.Word] = []
    scripts: list[shell_cmd.Word] = []
    words = iter(c.words[1:])
    ended = False
    for w in words:
        t, lead = w.text, _spread(w)
        if not ended and lead is not None and lead[:1] in ("", "-"):
            return True
        if ended or t == "-" or (w.static and not t.startswith("-")):
            operands.append(w)
        elif not w.static or (t != "--" and _filter_option(c.name, w, words, scripts)):
            return True
        else:
            ended = t == "--"
    if c.name == "uniq":
        return len(operands) > 1 or any(_spread(w) is not None for w in operands)
    return c.name == "sed" and any(
        not s.static or _spread(s) is not None or re.search("[wWe]", s.text)
        for s in scripts or operands[:1]
    )


def _spread(w: shell_cmd.Word) -> str | None:
    """Return the text before w's first unquoted glob or brace, None without one.

    Bash may make such a word (`./e*`, `./{a,b}`, `{1..3}`) several words, or another,
    each starting with that text.
    """
    before = ""
    for kind, s in w.parts:
        if kind == "lit" and (m := re.search(r"[*?\[{]", s)):
            return before + s[: m.start()]
        before += s
    return None


def _filter_option(
    name: str,
    w: shell_cmd.Word,
    words: Iterator[shell_cmd.Word],
    scripts: list[shell_cmd.Word],
) -> bool:
    """Return whether one option word (w) of a filter writes (_filter_writes).

    A long one by the names it is a prefix of (FILTER_LONGS): one that writes among
    them, or none, writes. The value it takes is read from words, a sed script added
    to scripts; a value that is computed or spreads (_spread) may be more words, any
    of them an option.
    """
    t = w.text
    got: shell_cmd.Word | None = None
    if t.startswith("--"):
        opt, eq, value = t[2:].partition("=")
        valued, flags, writes = FILTER_LONGS[name]
        hits = {opt} & (valued | flags) or {
            n for n in valued | flags if n.startswith(opt)
        }
        if not hits or hits & writes:
            return True
        if not eq and hits <= valued:
            got = next(words, w)
        if hits == {"expression"}:
            scripts.append(shell_cmd.literal(value) if eq else got or w)
    else:
        for k, ch in enumerate(t[1:], 1):
            if (name, ch) in (("sort", "o"), ("sed", "i"), ("sed", "f")):
                return True
            if ch in FILTER_VALUES[name]:
                rest = t[k + 1 :]
                got = shell_cmd.literal(rest) if rest else next(words, w)
                if ch == "e":
                    scripts.append(got)
                break
    return got is not None and (not got.static or _spread(got) is not None)


def _may_write(
    c: shell_cmd.Cmd, here: str | None, env: dict[str, str], command: str
) -> bool:
    """Return whether c may write a file that a script run after it holds (tri).

    Every command but those known to write none (WRITES_NONE, READS_ONLY, FILTERS by
    their words, git's GIT_NO_WRITE with no word that may be `--output` by its text or
    by what fills it in the command: _git_words) and those whose commands the walk
    reads instead: a runner's, an idle interpreter, one of the skill's own scripts. A
    list of writers passed what it missed (`git log --output=p.sh`, `awk '…>
    "p.sh"'`, a link to the script).
    """
    if not c.words or shell_cmd.runs(c.words) is not None or c.name in WRITES_NONE:
        return False
    if _tee_files(c) is not None:  # its files are redirect targets (_targets)
        return False
    if c.name in READS_ONLY or c.name in FILTERS:
        return c.name in FILTERS and _filter_writes(c)
    if c.name == "git" and (git := shell_cmd.git_args(c)) is not None:
        runs = GIT_NO_WRITE_RUNS.get(git[1] or "", ())
        no_write = git[1] in GIT_NO_WRITE
        words = _git_words(git[1], git[2], env, command) if no_write else None
        return words is None or any(
            t.startswith("--output") or shell_cmd.git_long(t, runs) for t, _ in words
        )
    spec = _interpreter(c.name)
    p = _program(spec, c.words) if spec is not None else None
    if p is not None and p.state == "idle":
        return False
    own = c.words[0] if p is None else p.file if not (p.bodies or p.modules) else None
    return not (
        own is not None
        and own.static
        and (p is not None or "/" in own.text)
        and _skill_script(own.text, here)
    )


def _writer(
    c: shell_cmd.Cmd, read: "_Text", here: str | None, env: dict[str, str]
) -> None:
    """Note c, a part that may write a file, as a writer of any or of its names."""
    if (names := _names_written(c, here, env)) is None:
        read.writes.writers.append(_part(c))
    else:
        read.writes.named.append((_part(c), names))
    read.writes.order.append((_part(c), True, read.writes.where[-1]))


def _names_written(
    c: shell_cmd.Cmd, here: str | None, env: dict[str, str]
) -> frozenset[str] | None:
    """Return the names an interpreter run on a program file may write; None, any.

    Each name its static words, the file's text (word-read as _interpreted reads it)
    and the line's variables hold, as a basename: what it writes elsewhere it could run
    itself, the word-read's stated limit. None for a body, stdin or module, a computed
    word, or a file the reader cannot open.
    """
    spec = _interpreter(c.name)
    p = _program(spec, c.words) if spec is not None else None
    if p is None or p.state or p.bodies or p.modules or p.file is None:
        return None
    path = _located(p.file.text, here) if all(w.static for w in c.words) else None
    try:
        text = pathlib.Path(path).read_text(errors="replace") if path else None
    except OSError:
        text = None
    if text is None:
        return None
    words = [w.text for w in c.words] + [text, *env.values()]
    return frozenset(
        n.rpartition("/")[2] for t in words for n in re.split(r"[^\w./+-]+", t) if n
    )


def _sets(word: shell_cmd.Word, command: str) -> int:
    """Return how often the command names the variables word expands, not as `$V`.

    Once is the one assignment that fills the word; more, a loop or a `read`, cannot
    be read.
    """
    refs = [m[1] for m in re.finditer(r"\$\{?([A-Za-z_]\w*)", word.text)]
    return sum(_mentions(v, command) for v in refs)


def _mentions(name: str, command: str) -> int:
    """Return how often the command names the variable name, not as `$name`.

    A `-` beside the name makes another word: `base-url` does not name `url`.
    """
    return len(re.findall(rf"(?<![\w${{-]){name}(?![\w-])", command))


def _filled(
    words: Sequence[shell_cmd.Word], env: dict[str, str], command: str
) -> str | None:
    """Return the words' text, each computed one filled by one assignment, or None.

    `C='gh pr merge 5'; bash -c "$C"` runs `gh pr merge 5`; a word the command's own
    assignments do not fill once may be any text.
    """
    out: list[str] = []
    for w in words:
        value = (
            w.text if w.static else w.expand(env) if _sets(w, command) == 1 else None
        )
        if value is None:
            return None
        out.append(value)
    return " ".join(out)


# what _visible writes for an expansion whose value is unknown: a name no line sets
UNKNOWN_VALUE = "${__unknown_value__}"


def _visible(words: Sequence[shell_cmd.Word]) -> str | None:
    """Return the text `eval` of words runs, each expansion an unknown word, or None.

    `eval "gh pr merge $N"` runs `gh pr merge` and one word not known: read as the
    direct line is. None when no word holds static text (`eval "$CMD"`): nothing in
    it can be read. A separator a value may hold is not guessed.
    """
    if not any(k != "exp" and s for w in words for k, s in w.parts):
        return None
    return " ".join(
        "".join(UNKNOWN_VALUE if k == "exp" else s for k, s in w.parts) for w in words
    )


def _computed(
    c: shell_cmd.Cmd, command: str, *, tri: bool
) -> list[shell_cmd.Cmd] | None:
    """Return the commands in the words of a computed name no assignment fills.

    _variants fills a name the line's static assignments set; one it sets otherwise
    (by `read`, to a glob or a computed value) is unknown (None). A name the command's
    own assignments do not set has only its own words read (text_commands); with tri
    it is unknown too (None): it may name any program.
    """
    if _sets(c.words[0], command) or tri:
        return None
    return text_commands(" ".join(w.text for w in c.words))


# The declaration builtins: a static `NAME=value` word of one assigns as a bare one.
DECLARES = frozenset({"export", "declare", "typeset", "readonly", "local"})


def _resolve(
    c: shell_cmd.Cmd, env: dict[str, str], read: _Text
) -> shell_cmd.Cmd | list[shell_cmd.Cmd] | None:
    """Return c with its computed name read (_computed), and record what it assigns.

    A bare assignment sets env, and so does a declaration (_declare) and a `for` list
    (_assign).
    """
    if not c.words:
        if c.listed:
            _assign(read, env, c.assigns, listed=True)
        else:
            for a in c.assigns:
                _assign(read, env, [a])
        return c
    if c.name in DECLARES:
        _declare(c, env, read)
        return c
    return c if c.words[0].static else _computed(c, read.command, tri=read.tri)


def _declare(c: shell_cmd.Cmd, env: dict[str, str], read: _Text) -> None:
    """Record what a declaration c (DECLARES) assigns.

    A static `NAME=value` or array word assigns as a bare one (`export P=npm; $P
    publish`, _assign). A bare name (`export V`, `readonly V`) keeps its value; one
    with an option the reader does not follow (DECLARE_SETS, a computed one) or a
    computed word beside it, or a computed value, leaves it unread (_unnamed); a static
    value so declared is kept, the unread value added (`export -n V=publish`). The
    case options of `declare`, `typeset` and `local` add readings: the name's later
    values are cased beside them (_attrs).
    """
    attributed = c.name in ATTRIBUTED
    sets = frozenset[str]() if attributed else DECLARE_SETS
    changes = any(
        not w.static or (w.text[:1] in "-+" and bool(set(w.text[1:]) & sets))
        for w in c.words[1:]
        if "=" not in w.text
    )
    on = _attrs(c) if attributed else frozenset[str]()
    for w in c.words[1:]:
        name, eq, value = w.text.partition("=")
        if not re.fullmatch(r"[A-Za-z_]\w*", name):
            continue
        if on:
            read.attrs[name] = read.attrs.get(name, frozenset()) | on
        if eq and (w.static or w.array is not None):
            _assign(read, env, [(name, shell_cmd.literal(value) if w.static else w)])
            if changes:  # its static value kept: the option only adds the unread
                read.unfilled.add(name)
        elif eq or changes or on & COMPUTES:  # the name may hold anything
            _unnamed(read, env, name)
        else:
            _mention(read, name)


# The declaration options: integer, lower or upper case, a reference to another name,
# an associative array. Those of `declare`, `typeset` and `local` add readings
# (_attrs); `export`'s and `readonly`'s add the value unread beside each static one
# (export's `-n` unexports).
DECLARE_SETS = frozenset("ilunA")
# The declarations whose options the reader follows (_attrs), the case ones (CASES),
# and those after which a name may hold a value unread: integer, reference,
# associative.
ATTRIBUTED = frozenset({"declare", "typeset", "local"})
CASES = frozenset("lu")
COMPUTES = frozenset("inA")


def _attrs(c: shell_cmd.Cmd) -> frozenset[str]:
    """Return the attributes (DECLARE_SETS) a declaration's options turn on.

    Each only adds readings, the raw value always kept: the reader does not follow
    where a declaration holds, so a `+l` or `+u` removes none. Given `-l` and `-u`
    together, bash cases neither.
    """
    on: set[str] = set()
    for w in c.words[1:]:
        if w.static and w.text[:1] == "-" and "=" not in w.text:
            on.update(set(w.text[1:]) & DECLARE_SETS)
    return frozenset(on - CASES if on >= CASES else on)


def _mention(read: _Text, name: str) -> None:
    """Count a word that names name and keeps its value (`export V`, _Text.fills)."""
    count, seen = read.fills.get(name, (0, []))
    read.fills[name] = (count + 1, seen)


def _unnamed(read: _Text, env: dict[str, str], name: str) -> None:
    """Count an assignment of name to a value the reader cannot name, unset in env.

    It adds no value and removes none: the line's static values of name are still
    each one it may take (`V=publish; [ -f x ] && V=$(cat y); npm $V`), and so is the
    value unread (_Text.unfilled).
    """
    _mention(read, name)
    read.unfilled.add(name)
    _ = env.pop(name, None)


def _assign(
    read: _Text,
    env: dict[str, str],
    assigns: Sequence[shell_cmd.Assign],
    *,
    listed: bool = False,
) -> None:
    """Record one assignment of a name (_Text.fills): each value it may give it.

    A `for` list (listed) gives each of its words, an array its elements; the last
    value is env's, as bash's own after it. A value the reader cannot name, a list
    word bash would split or glob, or an array with such an element gives none, the
    others still theirs, and the name may hold a value unread (_Text.unfilled); a
    last one unnamed leaves the name unset in env. An attribute declared on the line
    (_attrs) only adds readings, for the reader does not follow where it holds: a
    case each value cased beside it (_cased), integer, a reference or associative
    the value unread. A lone lookup of the WSL gateway gives the gateway
    (common.gateway_word).
    """
    name = assigns[0][0]
    attrs = read.attrs.get(name, frozenset())
    values: list[tuple[str, ...]] = []
    last: tuple[str, ...] | None = None
    for _, v in assigns:
        words = v.array if v.array is not None else [v]
        listing = v.array is not None or listed
        got = [
            None
            if listing and (_globbed(w) or not w.static)
            else _assigned_value(w, env, read)
            for w in words
        ]
        known = tuple(x for x in got if x is not None)
        last = known if len(known) == len(got) else None
        if last is None or attrs & COMPUTES:
            read.unfilled.add(name)
        if last is not None:
            values.append(last)
            for flag, case in (("l", str.lower), ("u", str.upper)):
                if (
                    flag in attrs
                    and (cased := tuple(_cased(x, case) for x in last)) != last
                ):
                    values.append(cased)
    count, seen = read.fills.get(name, (0, []))
    read.fills[name] = (count + 1, [*seen, *values])
    if last is None:
        _ = env.pop(name, None)
    else:
        env[name] = last[0] if last else ""


def _assigned_value(w: shell_cmd.Word, env: dict[str, str], read: _Text) -> str | None:
    """Return the value w gives a name (Word.expand), or None when it is unknown.

    A word that is one lookup of the WSL gateway gives the gateway where the line
    cannot change what the lookup runs (_gateway, common.gateway_word); outside WSL it
    stays unknown.
    """
    value = w.expand(env)
    if value is None and [k for k, _ in w.parts] == ["exp"]:
        return _gateway(w.parts[0][1], read)
    return value


# Shell builtins and reserved words that may change what a later command of the line
# runs or runs with: a function, an alias, a variable, the directory, the options
SHELL_STATE = frozenset(
    {
        *(".", "alias", "bind", "builtin", "caller", "cd", "command", "compgen"),
        *("complete", "compopt", "declare", "dirs", "disown", "enable", "eval"),
        *("exec", "export", "fc", "getopts", "hash", "history", "jobs", "let"),
        *("local", "mapfile", "popd", "printf", "pushd", "read", "readarray"),
        *("readonly", "set", "shift", "shopt", "source", "trap", "type", "typeset"),
        *("ulimit", "umask", "unalias", "unset", "wait"),
        *("case", "coproc", "do", "done", "elif", "else", "esac", "fi", "for"),
        *("function", "if", "in", "select", "then", "until", "while", "{", "}"),
        *("[[", "]]", "!", "time"),
    }
)
# The variables that change which program a name runs, or how a line splits
RESOLVING = frozenset({"PATH", "BASH_ENV", "ENV", "IFS"})


def _gateway(part: str, read: _Text) -> str | None:
    """Return the WSL gateway a substitution part looks up (common.gateway_word).

    Only on the line itself, never in text it runs (a script, a `-c` body), and only
    where the line cannot change what the lookup runs (_redefines); else None.
    """
    near = common.gateway_word(part)
    return near if near and read.depth == 0 and not _redefines(read.command) else None


@functools.cache
def _redefines(command: str) -> bool:
    """Return whether a line may change what a command it runs resolves to.

    A function definition (`name()`, `function`), a builtin or reserved word that
    changes the shell's state (SHELL_STATE), a computed command name, or an
    assignment to a RESOLVING variable, anywhere in it; text the reader cannot scan
    may too. Words read out of a static string (`bash -c '…'`) run in another shell.
    """
    if re.search(r"\(\s*\)|(?<![\w-])function(?![\w-])", command):
        return True
    try:
        simples = shell_cmd.simple_commands(command)
    except Exception:  # noqa: BLE001 — unreadable text may redefine anything
        return True
    for s in simples:
        if s.quoted:
            continue
        for w in s.words:
            m = re.match(r"([A-Za-z_]\w*)(?:\[[^]]*\])?\+?=", w.text)
            if m and w.parts and w.parts[0][0] == "lit":
                if m[1] in RESOLVING:
                    return True
                continue
            if not w.static or w.text in SHELL_STATE:
                return True
            break
    return False


def _cased(value: str, case: Callable[[str], str]) -> str:
    """Return value as a name declared lower (`l`) or upper (`u`) case holds it.

    Character by character, as bash maps them: a mapping longer than one character
    (`İ` lowers to `i̇`, `ß` uppers to `SS`) gives its first.
    """
    return "".join(case(ch)[:1] for ch in value)


def _globbed(w: shell_cmd.Word) -> bool:
    """Return whether an unquoted part of w holds a glob the shell expands."""
    return any(k == "lit" and re.search(r"[*?\[]", s) for k, s in w.parts)


# A parameter expansion the reader fills from the line's static values: `$V`, `${V}`,
# `${A[0]}`, `${A[@]}`, and a default, assigning or alternate value of static text.
FILL = re.compile(
    r"\$(?:(?P<n>[A-Za-z_]\w*)|\{(?P<b>[A-Za-z_]\w*)(?:\[(?P<i>\d+|[@*])\])?"
    r"(?:(?P<op>:?[-=+])(?P<x>[^}$`\\\"']*))?\})"
)
# The most commands one command's static values are read as, each set of them one.
FILLS = 32


def _variants(
    c: shell_cmd.Cmd, env: dict[str, str], read: _Text
) -> list[shell_cmd.Cmd]:
    """Return c with its computed words filled: one command for each set of values.

    A word the line's static assignments fill is read as each value its names may
    take (_choices), split into words as bash splits it: `V=test; V=publish; npm $V`
    and `for V in publish; do npm $V; done` run `npm publish`, `a="pr merge 1"; gh
    $a` runs `gh pr merge 1`. A word they do not fill whole may have its leading
    expansions filled (_head_filled). Any other computed word stays as it is.
    """
    alts: list[list[list[shell_cmd.Word]]] = []
    for w in c.words:
        got = None if w.static else _choices(w, env, read)
        if got is None and not w.static and (head := _head_filled(w, env, read)):
            got = [[head]]
        alts.append([[w]] if got is None else got)
    if all(a == [[w]] for a, w in zip(alts, c.words, strict=True)):
        return [c]
    combos: list[list[shell_cmd.Word]] = [[]]
    for a in alts:
        combos = [[*x, *y] for x in combos for y in a][:FILLS]
    out: list[shell_cmd.Cmd] = []
    for words in combos:
        filled = shell_cmd.Cmd(c.assigns, words, c.after)
        filled.loose, filled.via, filled.fed = c.loose, c.via, c.fed
        filled.fed_text, filled.redirects, filled.at = c.fed_text, c.redirects, c.at
        filled.origin = c.origin
        out.append(filled)
    return out


# A value a word's head or a script's argument is read as: plain URL text, no space,
# quote, glob or expansion in it
HEAD_VALUE = re.compile(r"[\w.:/@%+=,~-]*")


def _head_filled(
    w: shell_cmd.Word, env: dict[str, str], read: _Text
) -> shell_cmd.Word | None:
    """Return w with its leading expansions filled and its tail computed, or None.

    `u=http://127.0.0.1:1; curl -X POST "$u/$x"` posts to `http://127.0.0.1:1/$x`:
    each expansion up to the first that is not one static value of HEAD_VALUE text
    (_choices) or a lookup of the WSL gateway (common.gateway_word) is filled, the rest
    kept, so the word stays computed. None when no expansion was filled, or every one
    was by a name (_choices read the whole word).
    """
    head = shell_cmd.Word()
    filled = gateway = False
    for k, (kind, s) in enumerate(w.parts):
        if kind != "exp":
            head.add(kind, s)
            continue
        if (near := _gateway(s, read)) is not None:
            head.add("q", near)
            filled = gateway = True
            continue
        one = shell_cmd.Word()
        one.add("exp", s)
        one.source, one.end = f'"{s}"', len(s) + 2  # in place: never split
        got = _choices(one, env, read)
        value = got[0][0] if got and len(got) == 1 and len(got[0]) == 1 else None
        if not (
            value is not None and value.static and HEAD_VALUE.fullmatch(value.text)
        ):
            for rest in w.parts[k:]:
                head.add(*rest)
            return head if filled else None
        head.add("q", value.text)
        filled = True
    return head if gateway else None


def _choices(
    w: shell_cmd.Word, env: dict[str, str], read: _Text
) -> list[list[shell_cmd.Word]] | None:
    """Return the words a computed w may become, one list for each value it may take.

    Each name it expands is the line's static values of it (_taken); a name the line
    never sets is unset, read only by a default or alternate form (`${V:-x}`, `${V:+x}`:
    as bash, by whether it is set and not empty). Unquoted, the value is split on IFS
    (_fields). None when it stays computed: another expansion, a name set otherwise,
    `${A[@]}` inside a longer word, a glob.
    """
    names: dict[str, list[tuple[str, ...] | None]] = {}
    found: list[tuple[str, str, re.Match[str] | None]] = []
    for kind, s in w.parts:
        m = FILL.fullmatch(s) if kind == "exp" else None
        if kind == "exp" and (m is None or (m["i"] == "@" and len(w.parts) > 1)):
            return None
        if m is not None and (name := m["n"] or m["b"]) not in names:
            if (taken := _taken(name, read)) is None:
                return None
            names[name] = taken
        found.append((kind, s, m))
    raw = w.source[w.start : w.end] if w.source is not None else ""
    splits = '"' not in raw
    out: list[list[str]] = []
    combos: list[dict[str, tuple[str, ...] | None]] = [{}]
    for name, taken in names.items():
        combos = [{**x, name: t} for x in combos for t in taken][:FILLS]
    for values in combos:
        fields = _word_fields(found, values, splits, env, read.command)
        if fields is None:
            return None
        if fields not in out:
            out.append(fields)
    filled = [[shell_cmd.literal(f) for f in fields] for fields in out]
    # a name the line also sets to a value it cannot name may hold that: w unfilled
    unread = any(t != [None] and n in read.unfilled for n, t in names.items())
    return [*filled, [w]] if unread else filled


def _word_fields(
    found: Sequence[tuple[str, str, re.Match[str] | None]],
    values: dict[str, tuple[str, ...] | None],
    splits: bool,  # noqa: FBT001 - whether its expansions are unquoted
    env: dict[str, str],
    command: str,
) -> list[str] | None:
    """Return the words one word's parts (found) make with its names' values.

    `${A[@]}` alone is each element a word of its own, split when unquoted; a literal
    `~` first is the home. None: an expansion of a name that is unset, or a glob.
    """
    m = found[0][2] if len(found) == 1 else None
    if m is not None and m["i"] == "@" and not m["op"]:
        elements = values[m["n"] or m["b"]]
        if elements is None:
            return None
        out: list[str] = []
        for e in elements:
            if (got := _fields([(e, splits)], env, command)) is None:
                return None
            out += got
        return out
    pieces: list[tuple[str, bool]] = []
    for kind, s, m in found:
        if m is None:
            home = kind == "lit" and not pieces and (s == "~" or s[:2] == "~/")
            pieces.append((env.get("HOME", "~") + s[1:] if home else s, False))
            continue
        if (value := _expansion(m, values[m["n"] or m["b"]])) is None:
            return None
        pieces.append((value, splits))
    return _fields(pieces, env, command)


def _taken(name: str, read: _Text) -> list[tuple[str, ...] | None] | None:
    """Return each value the line's static assignments give name; [None], none set.

    A computed assignment adds no value and removes none. None when the line names it
    otherwise too (a `read`, `unset`), or when no static assignment gives it one
    (`export V` alone, `V=$(cat x)`).
    """
    mentions = _mentions(name, read.command)
    if not mentions:
        return [None]
    count, values = read.fills.get(name, (0, []))
    if count != mentions or not values:
        return None
    return [*values]


def _expansion(m: re.Match[str], elements: tuple[str, ...] | None) -> str | None:
    """Return a FILL expansion's value from its name's elements (None: unset).

    `$A` is the first element; an index past the last is unset. A default form
    (`-`, `=`) gives its text where the name is unset, an alternate one (`+`) where
    it is set; with `:`, empty counts as unset. None: a plain name that is unset.
    """
    index = m["i"]
    if index in ("@", "*"):
        value = " ".join(elements) if elements is not None else None
    else:
        k = int(index) if index else 0
        value = elements[k] if elements is not None and k < len(elements) else None
    op = m["op"]
    if not op:
        return value
    present = value is not None and (bool(value) or not op.startswith(":"))
    if op.endswith("+"):
        return m["x"] if present else ""
    return value if present and value is not None else m["x"]


def _fields(
    pieces: Sequence[tuple[str, bool]], env: dict[str, str], command: str
) -> list[str] | None:
    """Return the words bash makes of a word's pieces, each (text, whether it splits).

    A splitting piece is split on IFS (_ifs_split), its first and last fields joined
    to the text beside them; None when it holds a glob the shell expands.
    """
    out: list[str] = []
    current: str | None = None
    for text, splits in pieces:
        if not splits:
            current = (current or "") + text
            continue
        if re.search(r"[*?\[]", text):
            return None
        for k, f in enumerate(_ifs_split(text, env, command)):
            if k and current is not None:
                out.append(current)
                current = None
            if f:
                current = (current or "") + f
    return [*out, current] if current is not None else out


def _ifs_split(value: str, env: dict[str, str], command: str) -> list[str]:
    """Return value split on IFS, an empty first or last field for a separator there.

    `G='gh pr merge'; $G 5` runs gh, `E=; $E gh …` too. A command that touches IFS
    splits on the value read and on any punctuation too: one set again where it cannot
    be read (`unset`, `export`, `read`, a subshell) then only splits more than bash
    would, never less.
    """
    if not re.search(r"\bIFS\b", command):
        return re.split(r"\s+", value)
    ifs = "|[" + re.escape(env["IFS"]) + "]" if env.get("IFS") else ""
    return re.split(r"(?:[^\w./-]" + ifs + ")+", value)


def _script(
    target: shell_cmd.Cmd | shell_cmd.Opaque, here: str | None, depth: int
) -> tuple[shell_cmd.Word | None, str | None]:
    """Return the script file target runs and its text, None where it cannot be read.

    The text has its top-level `name=$N` read from the arguments it runs with (_bound).
    """
    if isinstance(target, shell_cmd.Opaque):
        script, args = target.script, target.args
        text = shell_cmd.read_script(script, here) if depth < SCRIPT_DEPTH else None
    else:
        script = target.words[0] if target.words and depth < SCRIPT_DEPTH else None
        args, text = target.words[1:], shell_cmd.run_script(script, here)
    return script, None if text is None else _bound(text, args)


# A script's column-0 `name=$N`, `name="$N"`, `name="${N:?…}"` or `${N:-…}` (N 1–9)
BOUND = re.compile(
    r"([A-Za-z_]\w*)=(\"?)\$(?:([1-9])|\{([1-9])(?::?[-?][^}]*)?\})\2(?=\s|$)"
)
# What moves a script's arguments: its `$N` is then not the argument it ran with
MOVES = re.compile(r"(?<![\w-])(?:shift|getopts)(?![\w-])|(?<![\w-])set\s+--(?!\S)")


def _bound(text: str, args: Sequence[shell_cmd.Word]) -> str:
    """Return a script's text with its top-level `name=$N` set to argument N.

    `bash k.sh http://127.0.0.1:1` runs k.sh's `url=$1` as `url='http://127.0.0.1:1'`:
    a column-0 line outside a function body (from `f() {` or `function f` to a
    column-0 `}`), argument N static HEAD_VALUE text. A script that moves its
    arguments (MOVES) is left as it is.
    """
    if MOVES.search(text):
        return text
    lines = text.splitlines(keepends=True)
    inside = False
    for k, line in enumerate(lines):
        if inside:
            inside = not line.startswith("}")
            continue
        if re.match(r"function\s|[A-Za-z_][\w-]*\s*\(\s*\)", line):
            inside = True
            continue
        if not (m := BOUND.match(line)):
            continue
        n = int(m[3] or m[4])
        arg = args[n - 1] if n <= len(args) else None
        if arg and arg.static and arg.text and HEAD_VALUE.fullmatch(arg.text):
            lines[k] = f"{m[1]}='{arg.text}'{line[m.end() :]}"
    return "".join(lines)


def _nested(
    read: _Text,
    script: shell_cmd.Word | None,
    text: str | None,
    here: str | None,
    part: str,
) -> tuple[list[shell_cmd.Cmd], list[Unknown]] | None:
    """Return the commands of a script the command runs (part) and its unknown parts.

    None if unreadable. One the reader cannot follow has its words read
    (text_commands): read from the command's text, its `eval "$CMD"` passed unseen.
    Without tri a part of it the reader cannot read adds its words, as bash_commands
    does; with tri it is the line's unknown part, and a script the reader fails on is
    K8: bash runs its lines up to the error. Each command it returns names the script
    as its origin, with the line its first word is on where that word was read from
    text; an inner script's own origin is kept.
    """
    if text is None or script is None:  # script is set wherever text was read
        return None
    found = _lines(text, here, read.depth + 1, tri=read.tri, within=read)
    if found is None and read.tri:
        return [], [Unknown("K8", part)]
    inner, unknown = found if found is not None else (text_commands(text), [])
    if unknown and not read.tri:
        inner, unknown = inner + text_commands(text), []
    for c in inner:
        if c.origin:
            continue
        w = c.words[0] if c.words else None
        line = text.count("\n", 0, w.start) + 1 if w and w.source == text else None
        c.origin = f"`{script.text}`" if line is None else f"`{script.text}:{line}`"
    return inner, unknown


def _rewritten(
    read: _Text,
    script: shell_cmd.Word | None,
    text: str | None,
    here: str | None,
    who: shell_cmd.Cmd | shell_cmd.Opaque,
) -> tuple[list[shell_cmd.Cmd], list[Unknown]] | None:
    """Return the reading of a script the reading may write (who), None if it cannot.

    K6 when the text written is not in the command (_written): the old contents once
    passed a publish the new ones ran. A static text written is read, then the file's
    text now (text, None when it cannot be opened): the reader does not order a run
    against its write, and a run before it runs the old contents. Run by its path (who
    names it first), each is read by its own `#!` line: pwsh's word by word
    (_pwsh_run), a shell's or none as a shell's; an append's begins with the file's
    (_written).
    """
    if script is None:
        return None
    found, new = _written(read, script, here, who)
    if not found:
        return None
    part = _part(who)
    if new is None:
        return [], [Unknown("K6", part)]
    if read.depth >= SCRIPT_DEPTH:
        return [], [Unknown("K1", part, deep=True)]
    texts = [new, *([text] if text else [])]
    words: list[shell_cmd.Cmd] = []
    if isinstance(who, shell_cmd.Cmd) and who.words and who.words[0] is script:
        disk = shell_cmd.read_script(script, here)
        words = [c for t in (new, disk) if t and _pwsh_run(t) for c in _word_read(t)]
        texts = [t for t in texts if not _pwsh_run(t)]
    found_in = _nested(read, script, "\n".join(texts), here, part) if texts else None
    inner, unknown = found_in if found_in is not None else ([], [])
    return words + inner, unknown


def _pwsh_run(text: str) -> bool:
    """Return whether a file's `#!` line names pwsh: run by its path, pwsh reads it."""
    name = _shebang_name(text) or ""
    return name.lower().removesuffix(".exe") in ("pwsh", "powershell")


def _written(
    read: _Text,
    script: shell_cmd.Word,
    here: str | None,
    who: shell_cmd.Cmd | shell_cmd.Opaque,
    *,
    config: bool = False,
) -> tuple[bool, str | None]:
    """Return whether the reading may write the script a part (who) runs, and the text.

    By its name (written: the static text, None when the reader cannot say). With tri
    also, the text then None: after a part that may write any file (_may_write) or one
    whose names hold the script's (_names_written; any for a link or a computed name),
    and where another part's redirect may write it — a target the reader cannot name,
    the same file (a link), or any target when the script is a link or has another
    name.
    A part's own redirect is one whose part runs the same words (_own); one of a part
    the walk has not reached, and that cannot run beside it, writes after the script
    ran (noted in later, for a loop). Only a script no earlier part may write is read
    from disk (noted in runs). A config file the program reads, not a script the
    reader reads (config), is written only by name or by a redirect: an earlier part
    may write it no more than the conftest.py a test run imports.
    """
    name = _basename(script.text) if script.static else ""
    if name in read.written:
        new = read.written[name]
        if new is not None and APPENDED in new:
            new = new.replace(APPENDED, shell_cmd.read_script(script, here) or "")
        return True, new
    if not read.tri:
        return False, None
    path = _located(script.text, here) if script.static else None
    linked = path is not None and _linked(path)
    own = {id(w) for w in _own(who)}
    at = read.writes.where[-1]
    after = False
    for t in read.writes.targets:
        if not own.intersection(map(id, t.words)) and (
            t.path is None or linked or (path is not None and _same(path, t.path))
        ):
            if id(t.part) in read.writes.walked or _beside(at, t.at):
                return True, None
            after = True
    if after:
        read.writes.later.append(_part(who))
    named = read.writes.named
    hit = any(linked or not name or name in ns for _, ns in named)
    if (read.writes.writers or hit) and not config:
        return True, None
    read.writes.runs.append(_part(who))
    read.writes.order.append((_part(who), False, read.writes.where[-1]))
    return False, None


def _linked(path: str) -> bool:
    """Return whether path is a symbolic link or a file with another name (a link)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or st.st_nlink > 1


def _same(path: str, target: str) -> bool:
    """Return whether two paths name one file: one real path, or one inode."""
    if os.path.realpath(path) == os.path.realpath(target):
        return True
    try:
        return pathlib.Path(path).samefile(target)
    except OSError:
        return False


def _dir_after(c: shell_cmd.Cmd, here: str | None) -> str | None:
    """Return the shell's directory after c: None after a `cd` to a computed path."""
    if c.name in ("pushd", "popd"):
        return None
    if c.name != "cd":
        return here
    to = next((w for w in c.words[1:] if w.text not in ("-L", "-P", "--")), None)
    path = _home(to.text if to else "~")
    if (to and (not to.static or to.text == "-")) or not (
        here or pathlib.Path(path).is_absolute()
    ):
        return None
    return os.path.normpath(pathlib.Path(here or "", path))


def _tools(
    c: shell_cmd.Cmd,
    *,
    tri: bool = False,
    text: str = "",
    depth: int = 0,
    bodies: list[int] | None = None,
) -> list[shell_cmd.Cmd] | None:
    """Return each `git` command in c and its first host tool or publisher, from there.

    None when a git subcommand is computed. Every `git` word counts (`sudo -u git git
    push`); only the first `gh`, `glab`, publisher, release tool or HTTP client, whose
    check reads all the words after it (each later one took the line to quadratic
    time). Each is named by its program (program_name: `gh.exe` is `gh`) and keeps its
    own words and c's wrappers (via; one c's own program runs adds that program), an
    HTTP client its stdin too. With tri, a DATA_ONLY program's words are searched for
    none, and a call to a function text defines adds the tools of each command its body
    runs whose program the call's words name (argflow.filled_calls, depth levels deep,
    bodies the reading's body commands left to read).
    With tri, a tool word in an argument of such a call that the function provably
    never runs (argflow.runs_argument) is skipped and the scan goes on to the next one;
    only the word is skipped, a substitution in an argument is still read as its own
    command.
    """
    out: list[shell_cmd.Cmd] = []
    if tri and bodies is not None and c.words and c.words[0].static:
        for f in argflow.filled_calls(c, text, depth, bodies):
            out += _tools(f, tri=True) or []
    names = [program_name(w) for w in c.argv]
    if tri and names[:1] and names[0] in DATA_ONLY:
        return out
    tools = (*HOSTS, *PUBLISHERS, *RELEASERS, *HTTP_TOOLS)
    seen: set[str] = set()
    for i, name in enumerate(names):
        if name != "git" and (name not in tools or name in seen):
            continue
        if (
            tri
            and i
            and bodies is not None
            and not argflow.runs_argument(c, i, text, depth, DATA_ONLY, budget=bodies)
        ):
            continue  # an argument the function provably never runs
        seen.add(name)
        named = shell_cmd.Cmd([], [shell_cmd.literal(name), *c.words[i + 1 :]])
        if (g := shell_cmd.git_args(named)) and g[1] is None:
            return None
        tool = shell_cmd.Cmd([], c.words[i:])
        # run by the program before it, the tool is not known to run here
        tool.via = (*c.via, names[0]) if i else c.via
        if name in HTTP_TOOLS:  # its stdin, which httpie sends as a body
            tool.after, tool.fed, tool.fed_text = c.after, c.fed, c.fed_text
            tool.redirects = c.redirects
        out.append(tool)
    return out


def _positions(words: Sequence[shell_cmd.Word]) -> list[int]:
    """Return where the words name a command: the first, and each one a RUNNERS runs.

    After a runner's options (`xargs -I{} cmd`), or after each of
    find's FIND_RUNS words. Only there does an `eval` or shell word run a body:
    anywhere in the words, `echo eval` dropped the line and the script after it.
    """
    out: list[int] = []
    i = 0
    while i < len(words):
        out.append(i)
        name = _basename(words[i].text)
        if name == "find":
            return out + [k + 1 for k, w in enumerate(words) if w.text in FIND_RUNS]
        if name not in RUNNERS:
            break
        j = i + 1
        while (
            j < len(words) and words[j].text.startswith("-") and words[j].text != "--"
        ):
            j += 2 if words[j].text in RUNNERS[name] else 1
        i = j + (j < len(words) and words[j].text == "--")
    return out


def _body_of(e: shell_cmd.Opaque, command: str) -> Body | None:
    """Return a Body for text a shell runs that the reader cannot see, when computed.

    A computed `eval` or `-c` string (`eval $Z`), a shell's computed script path
    (`bash "$F"`), or a shell reading stdin in a command with an expansion (`echo "$C"
    | bash`, `bash <<< "$C"`): each may run any command. None for a static one.
    """
    if e.script is not None:
        computed = not (e.sourced or e.script.static)
        return Body([], [shell_cmd.literal(str(e)), e.script]) if computed else None
    stdin = not e.words or e.words[0].text == "-"
    if any(not w.static for w in e.words) or (
        stdin and not e.sourced and re.search(r"[$`]", command)
    ):
        return Body([], [shell_cmd.literal(str(e)), *e.words])
    return None


def _runs(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return the commands of each shell or `eval` c runs, and the parts unread.

    Where c's words name a command (_positions: `xargs sh -c "$C"`) and, whatever the
    options before it, at each shell's `-c` body and computed `eval` (_body): the
    runner tables misread `sudo -Eu root bash -c "$C"`, which passed. A runner with
    its own grammar (sudo, su, ssh, `uv run`) is read by _runner instead.
    """
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    at = _positions(c.words)
    for i, w in enumerate(c.words):
        if (i in at and _basename(w.text) in ("eval", *shell_cmd.SHELLS)) or (
            _shell_body(c.words, i) is not None
        ):
            ran, missed = _walk(shell_cmd.command_events(c.words[i:]), read, here, env)
            out += ran
            unknown += missed
    return [*out, *_body(c.words)], unknown


def _runner(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]] | None:
    """Return the commands a runner c runs (shell_cmd.runs) and the parts unread.

    None when c is no runner. Its command is walked as the command it is, its line
    (`su -c`, ssh's remote command) as a shell line (_shell_line), each in the
    directory it runs in: the runner's chdir, none the reader can name when it runs
    away (`sudo -i`, ssh's remote host). A shell it starts that reads stdin runs what
    c is fed (_fed), K2 when it is fed nothing the reader can see. Any other form is
    K4, unless the grammar lists it as running nothing: each form the grammar did not
    know, read as running nothing, passed what it ran (`sudo -s < f`).
    """
    ran = shell_cmd.runs(c.words)
    if ran is None:
        return None
    if ran.unknown is not None:
        return [], [Unknown("K4", _part(c))]
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    for line in ran.local:  # ssh's ProxyCommand runs here
        found = _shell_line(line, c, read, here, env)
        out, unknown = out + found[0], unknown + found[1]
    there = here if ran.chdir is None else _dir_after(_cd(ran.chdir), here)
    there = None if ran.away else there
    if (fed := _fed(c, ran, read, (here, there))) is not None:
        found = fed
    elif ran.words:
        found = _walk(shell_cmd.command_events(ran.words), read, there, dict(env))
    elif ran.line is not None:
        found = _shell_line(ran.line, c, read, there, env)
    elif ran.idle:
        return out, unknown
    else:  # a shell fed nothing (K2), or a form the grammar does not read (K4)
        return out, [*unknown, Unknown("K2" if ran.starts else "K4", _part(c))]
    return out + found[0], unknown + found[1]


def _cd(to: shell_cmd.Word) -> shell_cmd.Cmd:
    """Return the `cd` to a runner's directory, as _dir_after reads one."""
    return shell_cmd.Cmd([], [shell_cmd.literal("cd"), to])


def _shell_line(
    line: shell_cmd.Word,
    c: shell_cmd.Cmd,
    read: _Text,
    here: str | None,
    env: dict[str, str],
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return the commands of a shell line runner c runs, and the parts unread.

    A computed line is read when one assignment fills it (_filled), else K3.
    """
    text = line.text if line.static else _filled([line], env, read.command)
    if text is None:
        return [], [Unknown("K3", _part(c))]
    return _walk(shell_cmd.events(text), read, here, dict(env))


def _fed(
    c: shell_cmd.Cmd,
    ran: shell_cmd.Runs,
    read: _Text,
    dirs: tuple[str | None, str | None],
) -> tuple[list[shell_cmd.Cmd], list[Unknown]] | None:
    """Return what a shell runner c starts reads on stdin, None when it reads none.

    A shell it runs with no `-c` or script (`sudo bash < f`), or the shell it starts
    with no command (`sudo -s < f`, `ssh h < f`: Runs.starts), runs c's stdin: the
    static text it is fed, or the file, read only when c is the line alone, as
    events() reads `bash < f` (an earlier command may write it). Else K2. dirs: where
    the file is opened from, and where its commands run.
    """
    here, there = dirs
    if c.fed is None and c.fed_text is None:
        return None
    if not (ran.starts or _reads_stdin(ran.words)):
        return None
    part = _part(c)
    old = shell_cmd.read_script(c.fed, here) if c.fed is not None else None
    if (more := _rewritten(read, c.fed, old, there, c)) is not None:
        return more
    if c.fed_text is not None:
        text = c.fed_text
    elif c.fed is not None and read.depth < SCRIPT_DEPTH and _alone(read.command):
        text = shell_cmd.read_script(c.fed, here)
    else:
        text = None
    found = _nested(read, c.fed or shell_cmd.literal("-"), text, there, part)
    return found if found is not None else ([], [Unknown("K2", part)])


def _reads_stdin(words: Sequence[shell_cmd.Word]) -> bool:
    """Return whether words run a shell that reads its program on stdin (`bash -s`)."""
    found = shell_cmd.command_events(list(words)) if words else []
    e = found[0][1] if len(found) == 1 else None
    return (
        isinstance(e, shell_cmd.Opaque)
        and e.script is None
        and e.option is None
        and e.shell is not None
        and (not e.words or e.words[0].static)
    )


def _alone(command: str) -> bool:
    """Return whether command is one simple command, or `cat FILE |` and one."""
    cmds = [e for k, e in shell_cmd.events(command) if k != "open" and e is not None]
    return len(cmds) == 1 or (
        len(cmds) == 2  # noqa: PLR2004 - `cat FILE` piped into it
        and isinstance(cmds[0], shell_cmd.Cmd)
        and cmds[0].name == "cat"
    )


def _part(c: shell_cmd.Cmd | shell_cmd.Opaque) -> str:
    """Return a part's words as a hold quotes them, one space apart.

    An Opaque's are its program, the first name its text quotes, then its script word
    or its words (`bash missing.sh`, `eval $X`).
    """
    if isinstance(c, shell_cmd.Cmd):
        return " ".join(c.argv)
    program = m[1] if (m := re.search(r"`([^`]+)`", c)) else ""
    words = [c.script] if c.script is not None else c.words
    return " ".join([program, *(w.text for w in words)]).strip()


def _opens(text: str, here: str | None) -> bool:
    """Return whether the file a command word names can be opened now, from here."""
    path = pathlib.Path(_home(text))
    if not path.is_absolute():
        if not here:
            return False
        path = pathlib.Path(here) / path
    try:
        return path.is_file() and os.access(path, os.R_OK)
    except OSError:
        return False


def _by_path(c: shell_cmd.Cmd, here: str | None, depth: int) -> list[Unknown]:
    """Return a K1 for a command run by a path that cannot be opened now.

    A shell script past SCRIPT_DEPTH, left unread, is one too. Whatever its name: a
    path the line fills first runs what was put there (`cp ./sub/npm ./npm; ./npm
    install`).
    """
    w = c.words[0] if c.words else None
    if w is None or not w.static or "/" not in w.text:
        return []
    if depth >= SCRIPT_DEPTH and shell_cmd.run_script(w, here) is not None:
        return [Unknown("K1", _part(c), deep=True)]
    if _opens(w.text, here):
        return []
    return [Unknown("K1", _part(c))]


def _interpreter(name: str) -> _Interp | None:
    """Return the options of the interpreter a command name runs, None for any other."""
    if not INTERPRETERS.fullmatch(name):
        return None
    return INTERPRETER_OPTIONS[_interp_key(name)]


def _interp_key(name: str) -> str:
    """Return the INTERPRETER_OPTIONS key of an interpreter's command name.

    pypy is a Python: its options, variables and modules are Python's.
    """
    name = re.sub(r"^pypy", "python", name)
    return next((k for k in ("python", "node") if name.startswith(k)), name)


class _Program(NamedTuple):
    """What an interpreter's words run (_program).

    bodies and modules, the values of its body and module options; dirs, those of
    `-I`, where perl and ruby look for a module first; warns, Python's warning filters
    (`-W`, `-X warnings=`); file, the word naming its program file, None for none;
    end, where its program's arguments start; state, "" for a program read so,
    "stdin" for one it reads on stdin, "idle" when it runs nothing, else the option
    the reader does not know.
    """

    bodies: list[shell_cmd.Word]
    modules: list[shell_cmd.Word]
    dirs: list[shell_cmd.Word]
    warns: list[shell_cmd.Word]
    file: shell_cmd.Word | None
    end: int
    state: str


def _program(spec: _Interp, words: Sequence[shell_cmd.Word]) -> _Program:
    """Return what an interpreter's words run, its options read as spec lists them."""
    got = _Program([], [], [], [], None, len(words), "")
    i = 1
    while i < len(words):
        if (end := _operand(words, i, body=bool(got.bodies))) is not None:
            return got._replace(file=end[0], end=end[1], state=end[2])
        i += 1
        for pair in _cluster(spec.flags, words[i - 1].text, grouped=spec.grouped):
            state, i = _take(spec, pair, words, i, got)
            if state is not None:
                return got._replace(end=i, state=state)
    return got._replace(state="" if got.bodies else "stdin")


def _operand(
    words: Sequence[shell_cmd.Word], i: int, *, body: bool
) -> tuple[shell_cmd.Word | None, int, str] | None:
    """Return the file, end and state of an interpreter whose words[i] is no option.

    None for an option. With a body (body), a word is its program's first argument; a
    computed word that may be an option is one the reader does not know.
    """
    w, t = words[i], words[i].text
    if t == "--":
        more = i + 1 < len(words) and not body
        return (
            words[i + 1] if more else None,
            i + 1 + more,
            "" if more or body else "stdin",
        )
    if t == "-":
        return None, i + 1, "" if body else "stdin"
    if not t.startswith("-"):
        return (None, i, "") if body else (w, i + 1, "")
    return None if w.static else (None, i + 1, t)


def _cluster(
    flags: frozenset[str], t: str, *, grouped: bool
) -> list[tuple[str, str | None]]:
    """Return the options a program's option word holds, each with its value.

    A long one with its `=` value; grouped one-letter flags, then one option with the
    rest of the word as its value (`-Bc`, `-Wignore`); None where the word holds none.
    """
    if t.startswith("--") or not grouped:
        key, eq, rest = t.partition("=")
        return [(key, rest if eq else None)]
    out: list[tuple[str, str | None]] = []
    for j in range(1, len(t)):
        flag = f"-{t[j]}" in flags
        out.append((f"-{t[j]}", None if flag else t[j + 1 :] or None))
        if not flag:
            break
    return out


def _take(
    spec: _Interp,
    pair: tuple[str, str | None],
    words: Sequence[shell_cmd.Word],
    i: int,
    got: _Program,
) -> tuple[str | None, int]:
    """Read one option (pair) into got: the state it ends in, None to read on, and i.

    Its value the rest of its word or words[i]; "idle" for one that runs nothing, ""
    for one after which the words are the program's, the option for one the reader
    does not know.
    """
    opt, joined = pair
    if opt in spec.idle:
        return "idle", i
    if (opt in spec.flags and joined is None) or opt in spec.joined:
        return None, i
    if opt not in spec.valued | spec.bodies | spec.modules or not (
        joined is not None or i < len(words)
    ):
        return opt, i
    value = shell_cmd.literal(joined) if joined is not None else words[i]
    i += joined is None
    if opt in spec.bodies:
        got.bodies.append(value)
    elif opt in spec.modules:
        got.modules.append(value)
    elif opt == "-I":
        got.dirs.append(value)
    elif opt == "-W" or (
        opt == "-X" and not (value.static and not value.text.startswith("warnings"))
    ):
        got.warns.append(value)
    return ("" if opt in spec.ends else None), i


def _split(text: str) -> list[str]:
    r"""Return text's words split on every character outside `[\w./:@=+-]`.

    A list-form argv (`["gh","release","create"]`) reads as its words.
    """
    return re.sub(r"[^\w./:@=+-]+", " ", text).split()


def _word_read(text: str) -> list[shell_cmd.Cmd]:
    """Return the commands an interpreter's program names, read word by word."""
    return text_commands(" ".join(_split(text)))


def _said(text: str, part: str, lang: str) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what an interpreter body names, and K7 when it may start a process.

    The reading of a body classify finds unreadable, of pwsh's, and of every body in a
    line that is more than its interpreter (_unseen); a body that starts no process or
    only calls the reader reads is read by _body_reading. Each command names the body of
    lang, the interpreter's program, as its origin. A method call is read a second time
    as its method's name (`sh.gh('pr', 'merge', '1')` as `gh pr merge 1`): a library
    may run a program it names that way.
    """
    said = _word_read(text)
    if (bare := METHOD_OWNER.sub(" ", text)) != text:
        said += _word_read(bare)
    for c in said:
        c.origin = f"a `{lang}` body the check could not read"
    return said, [Unknown("K7", part)] if SPAWNS.search(text) else []


def _skill_script(text: str, here: str | None) -> bool:
    """Return whether a program file's real path lies under SKILL_SCRIPTS.

    Resolved: a link there to a file elsewhere is that file.
    """
    path = pathlib.Path(_home(text))
    if not path.is_absolute():
        if not here:
            return False
        path = pathlib.Path(here) / path
    return pathlib.Path(os.path.realpath(path)).is_relative_to(SKILL_SCRIPTS)


def _gate(
    c: shell_cmd.Cmd,
    words: Sequence[shell_cmd.Word],
    read: _Text,
    here: str | None,
    env: dict[str, str],
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what the skill's gate runner runs: its words after `--`, the unread.

    One word is the `bash -c` line it runs, several the command (gate.py), in its
    `--repo` directory.
    """
    texts = [w.text for w in words]
    if "--" not in texts:
        return [], []
    k = texts.index("--")
    there = here
    for i, t in enumerate(texts[:k]):
        key, eq, value = t.partition("=")
        if not re.fullmatch(r"--r(?:e(?:po?)?)?", key) or not (eq or i + 1 < k):
            continue
        to = (
            words[i + 1]
            if not eq
            else shell_cmd.literal(value)
            if words[i].static
            else words[i]
        )
        there = _dir_after(_cd(to), here)
    after = list(words[k + 1 :])
    if len(after) == 1:
        return _shell_line(after[0], c, read, there, env)
    return (
        _walk(shell_cmd.command_events(after), read, there, dict(env))
        if after
        else ([], [])
    )


def _file_read(
    word: shell_cmd.Word,
    c: shell_cmd.Cmd,
    read: _Text,
    here: str | None,
    env: dict[str, str],
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what an interpreter's program file runs (word), and the parts unread.

    A file the line may write is K6, or its static text and the file's now read
    together (_written); then one of the skill's own scripts is not read, the gate
    runner's command (c's words after word) read instead; else the file's text, K1 if
    it cannot be opened now (_program_text).
    """
    part = _part(c)
    at = next((k for k, x in enumerate(c.words) if x is word), len(c.words))
    rest = c.words[at + 1 :]
    if not word.static:
        if (filled := _filled([word], env, read.command)) is None:
            return [], [Unknown("K1", part)]
        word = shell_cmd.literal(filled)
    name = _basename(word.text)
    found, new = _written(read, word, here, c)
    if found:
        if new is None:
            return [], [Unknown("K6", part)]
        disk = shell_cmd.read_script(word, here) or ""
        heads = (new, disk) if at == 0 else ()
        return _program_text(new + "\n" + disk, c, part, heads=heads)
    if _skill_script(word.text, here):
        return _gate(c, rest, read, here, env) if name == "gate.py" else ([], [])
    if (text := shell_cmd.read_script(word, here)) is None:
        return [], [Unknown("K1", part)]
    return _program_text(text, c, part, heads=(text,) if at == 0 else ())


def _program_text(
    text: str, c: shell_cmd.Cmd, part: str, *, heads: Sequence[str] = ()
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what a program file's text runs: pwsh's word by word, as a shell's.

    The interpreter is c's, or, when c runs the file itself, the `#!` one of heads
    (the text written and the file's now, either naming pwsh): `./x.ps1` under
    `#!/usr/bin/env pwsh` is read as `pwsh -File x.ps1`.
    Another language's text is never read as commands: a docstring, comment or help
    string that names one runs nothing. K7 when it may start a process (SPAWNS).
    """
    pwsh = c.name.lower().removesuffix(".exe") in ("pwsh", "powershell")
    if any(map(_pwsh_run, heads)) if heads else pwsh:
        return _word_read(text), []
    return [], [Unknown("K7", part)] if SPAWNS.search(text) else []


def spawn_readings(
    cmd: shell_cmd.Cmd, command: str, *, env: dict[str, str] | None = None
) -> list[BodyReading]:
    """Return each program text an interpreter command runs, classified (classify).

    The bodies of an INTERPRETERS program (`-c`, `-e`) or an awk, php, lua, deno or
    bun one (_inline), then the text it reads its program from on stdin
    (_stdin_reading). A computed body filled by one assignment in env is read (_filled),
    else its text is None and it is unreadable. None for pwsh, a shell read as one, for
    a program that runs nothing and for any other command. command, the line cmd is in.
    """
    found = _program_bodies(cmd)
    if found is None:
        return []
    lang, bodies, stdin = found
    out = _option_readings(cmd, lang, bodies, command, env)
    if stdin and (fed := _stdin_reading(cmd, lang, command)) is not None:
        out.append(fed)
    return out


def _program_bodies(
    c: shell_cmd.Cmd,
) -> tuple[str, list[shell_cmd.Word | None], bool] | None:
    """Return the language of c's program, its body words, and whether stdin is one.

    None for pwsh and for a program that runs nothing (spawn_readings).
    """
    spec = _interpreter(c.name)
    if spec is not None:
        p = _program(spec, c.words)
        bodies: list[shell_cmd.Word | None] = [*p.bodies]
        return (
            None
            if p.state == "idle"
            else (_interp_key(c.name), bodies, p.state == "stdin")
        )
    lang = _lang(c)
    got = _inline(c)
    if lang is None or got.state == "idle":
        return None
    return lang, got.bodies, got.state == "stdin"


def _lang(c: shell_cmd.Cmd) -> str | None:
    """Return the language classify reads c's program in, None for pwsh (a shell)."""
    if _interpreter(c.name) is not None:
        return _interp_key(c.name)
    name = c.name.lower().removesuffix(".exe")
    if name in ("pwsh", "powershell"):
        return None
    return "awk" if name in AWKS else name


def _option_readings(
    c: shell_cmd.Cmd,
    lang: str,
    bodies: Sequence[shell_cmd.Word | None],
    command: str,
    env: dict[str, str] | None,
) -> list[BodyReading]:
    """Return the readings of a program's body words (spawn_readings).

    A static body's text, a computed one's filled by one assignment in env (_filled);
    None for one computed, unfilled or encoded.
    """
    part = _part(c)
    return [
        _reading(
            lang,
            part,
            None
            if w is None
            else w.text
            if w.static
            else None
            if env is None
            else _filled([w], env, command),
        )
        for w in bodies
    ]


def _stdin_reading(c: shell_cmd.Cmd, lang: str, command: str) -> BodyReading | None:
    """Return the reading of the program c reads on stdin, None where it is no text.

    The static text it is fed, else its heredoc's body (_heredoc), None when that
    expands.
    """
    if c.fed_text is not None:
        return _reading(lang, _part(c), c.fed_text)
    if (doc := _heredoc(c, command)) is not None:
        return _reading(lang, _part(c), None if doc.expands else doc.body)
    return None


def _reading(lang: str, part: str, text: str | None) -> BodyReading:
    """Return a body's reading: what it starts, unreadable when computed (None)."""
    return BodyReading(
        lang, part, text, UNREADABLE if text is None else classify(lang, text)
    )


def _spawn_lines(
    r: BodyReading, read: _Text, here: str | None
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what the spawn calls of a read body run, and the parts unread.

    Each line is read as a `bash -c` operand is (_nested).
    """
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    for line in r.spawned.lines:
        more = _nested(read, shell_cmd.literal("-"), line, here, r.part) or ([], [])
        out, unknown = out + more[0], unknown + more[1]
    return out, unknown


def _body_reading(
    r: BodyReading, c: shell_cmd.Cmd, read: _Text, here: str | None
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what a body of the interpreter c runs (tri), and the parts unread.

    A computed body is K3. An unreadable one, or pwsh's, is read word by word (_said).
    One that starts no process runs nothing; one whose every start is a call the
    reader reads runs those calls' lines (_spawn_lines), each named as the body it
    came from, K7 for a call whose command it builds. Either is kept in covered, to be
    read word by word unless its interpreter starts the line (_unseen).
    """
    lang = program_name(c.name)
    if r.text is None:
        return [], [Unknown("K3", r.part)]
    if r.spawned.state == "unreadable" or _lang(c) is None:
        return _said(r.text, r.part, lang)
    read.writes.covered.append((r.text, r.part, lang, c))
    cmds, unknown = _spawn_lines(r, read, here)
    for x in cmds:
        x.origin = f"a spawn call in the `{lang}` body"
    return cmds, unknown + ([Unknown("K7", r.part)] if r.spawned.k7 else [])


def _interpreted(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return the commands an interpreter c's program names, and the parts unread.

    Its file's text word by word (_file_read); a body by what it starts (_body_reading):
    nothing when it starts no process, the lines of the spawn calls it reads, else word
    by word with K7 when it names what starts a process (SPAWNS), K3 when computed; the
    program it reads on stdin as a body (static text) or a file, K2 when the reader
    cannot see it; a module by path,
    or Python's from the directory it runs in. An option the reader does not know is
    K4, and so is a variable it reads code or options from (_injected) or a warning
    filter naming a module (_dotted). A `./f` whose `#!` names no shell is read as its
    interpreter's file, that interpreter's variables checked first.
    """
    part = _part(c)
    spec = _interpreter(c.name)
    if spec is None:
        return _by_shebang(c, read, here, env)
    key = _interp_key(c.name)
    p = _program(spec, c.words)
    if _injected(c, key, read, here, env) or _dotted(p.warns):
        return [], [Unknown("K4", part)]
    if p.state not in ("", "stdin"):
        return [], [] if p.state == "idle" else [Unknown("K4", part)]
    found = [
        _body_reading(r, c, read, here)
        for r in _option_readings(c, key, p.bodies, read.command, env)
    ]
    found += [_module(c, w, read, here, env) for w in p.modules]
    if p.file is not None:
        found.append(_file_read(p.file, c, read, here, env))
    elif p.state == "stdin":
        found.append(_stdin(c, read, here, env))
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    for cmds, missed in found:
        out, unknown = out + cmds, unknown + missed
    return out, unknown


def _by_shebang(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what a `./f` whose `#!` names an interpreter, no shell, runs.

    Its file read as that interpreter's, K4 when a variable of it is set (_injected).
    """
    w = c.words[0] if c.words else None
    text = shell_cmd.read_script(w, here) if w and "/" in w.text else None
    if w is None or not text or not text.startswith("#!"):
        return [], []
    if shell_cmd.SHELL_SHEBANG.match(text):
        return [], []
    key = _shebang_key(text)
    if key is not None and _injected(c, key, read, here, env):
        return [], [Unknown("K4", _part(c))]
    return _file_read(w, c, read, here, env)


def _injects_key(name: str) -> str | None:
    """Return the INJECTS key of the interpreter a program name runs, or None."""
    if INTERPRETERS.fullmatch(name):
        return _interp_key(name)
    if re.fullmatch(r"lua(?:\d(?:\.\d)?)?|luajit", name):
        return "lua"
    return "php" if re.fullmatch(r"php(?:\d(?:\.\d)?)?(?:-cli)?", name) else None


def _shebang_key(text: str) -> str | None:
    """Return the INJECTS key of the interpreter a file's `#!` line names, or None."""
    name = _shebang_name(text)
    return _injects_key(name) if name else None


def _shebang_name(text: str) -> str | None:
    """Return the base name of the interpreter a file's `#!` line names, or None.

    `#!/usr/bin/env [-S] [NAME=v] perl -w` names perl, as `#!/usr/bin/perl -w` does.
    """
    if not text.startswith("#!"):
        return None
    words = text.partition("\n")[0][2:].split()
    if words and _basename(words[0]) == "env":
        words = [x for x in words[1:] if not x.startswith("-") and "=" not in x]
    return _basename(words[0]) if words else None


def _injected(
    c: shell_cmd.Cmd, key: str, read: _Text, here: str | None, env: dict[str, str]
) -> bool:
    """Return whether an interpreter (key) c runs may read code the reader does not.

    A variable of INJECTS set (_set); for Python, a module site imports at start-up
    from its path (_site).
    """
    if any(_set(c, v, read, env) for v in INJECTS[key]):
        return True
    return key == "python" and _site(c, read, here, env)


def _site(c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]) -> bool:
    """Return whether Python c may import a SITE_MODULES module from its PYTHONPATH.

    A directory there holding one, as a file or a package; a computed PYTHONPATH, or a
    relative one where the reader cannot name the directory it runs in, too; and one
    the line may write there first (_site_written).
    """
    dirs = _search(c, MODULE_PATHS["python"], [], read, env)
    if dirs is None or (dirs and _site_written(read, dirs)):
        return True
    for d in dirs:
        path = pathlib.Path(_home(d))
        if not path.is_absolute():
            if not here:
                return True
            path = pathlib.Path(here) / path
        try:
            if any(next(path.glob(f"{m}*"), None) for m in SITE_MODULES):
                return True
        except OSError:
            return True
    return False


def _site_written(read: _Text, dirs: Sequence[str]) -> bool:
    """Return whether the reading may write a SITE_MODULES module into one of dirs.

    A name it writes (_Text.written) that is one or names one of dirs (`cp f ev/`);
    with tri, a redirect target the reader cannot name or one passing through such a
    module's name, or a part before that may write any file, as for a script
    (_written). The old contents are never what Python imports then.
    """
    names = {_basename(d.rstrip("/")) for d in dirs}

    def site(name: str) -> bool:
        return name.partition(".")[0] in SITE_MODULES

    if any(site(n) or n in names for n in read.written):
        return True
    if not read.tri:
        return False
    if any(site(n) or n in names for _, ns in read.writes.named for n in ns):
        return True
    return bool(read.writes.writers) or any(
        t.path is None or any(map(site, pathlib.PurePath(t.path).parts))
        for t in read.writes.targets
    )


def _dotted(warns: Sequence[shell_cmd.Word]) -> bool:
    """Return whether a Python warning filter (`-W`) names a category by its module.

    `::mod.Class` imports mod; a computed filter may. `error`, `ignore::Warning` not.
    """
    for w in warns:
        fields = w.text.removeprefix("warnings=").split(":")
        if not w.static or "." in "".join(fields[2:3]):
            return True
    return False


def _stdin(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what an interpreter c reads its program from stdin names, the unread.

    Static text fed (a heredoc too, _heredoc) is a body, read by what it starts
    (_body_reading), K3 for a heredoc that expands; a file, read as _fed reads one (the
    line alone, or written by it); else K2.
    """
    part = _part(c)
    if (fed := _stdin_reading(c, _lang(c) or "", read.command)) is not None:
        return _body_reading(fed, c, read, here)
    if c.fed is not None and (
        _basename(c.fed.text) in read.written or _alone(read.command)
    ):
        return _file_read(c.fed, c, read, here, env)
    return [], [Unknown("K2", part)]


def _heredoc(c: shell_cmd.Cmd, command: str) -> shell_cmd.Heredoc | None:
    """Return the heredoc c reads on stdin, as heredocs() finds it in command.

    events() drops the text a command is fed where the line may define a function
    (`()`), which a shell's `echo` may then be; Python's calls hold `()` everywhere,
    and a heredoc's text is no command's output.
    """
    n = len(c.argv)
    docs = shell_cmd.heredocs(command)
    return next((h for h in docs if [w.text for w in h.words][-n:] == c.argv), None)


def _module(
    c: shell_cmd.Cmd,
    w: shell_cmd.Word,
    read: _Text,
    here: str | None,
    env: dict[str, str],
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what a module an interpreter loads by name (w) names, and the unread.

    One given by path is its file (_file_read). One by name is looked for in `-I`'s
    directories (_Program.dirs), the interpreter's MODULE_PATHS variables' and, for
    Python's `-m`, the directory it runs in: each file found there is read (the order
    the interpreter looks in then does not matter). A computed directory is K4, and so
    is a relative one where the reader cannot name the directory it runs in; a module
    found in none is a library's, not read.
    """
    if not w.static:
        return [], [Unknown("K3", _part(c))]
    if "/" in w.text or w.text.startswith("."):
        return _file_read(w, c, read, here, env)
    key = _interp_key(c.name)
    spec = INTERPRETER_OPTIONS[key]
    found = _search(c, MODULE_PATHS[key], _program(spec, c.words).dirs, read, env)
    dirs = [*(found or []), *(["."] if key == "python" else [])]
    if found is None or not (here or all(pathlib.Path(d).is_absolute() for d in dirs)):
        return [], [Unknown("K4", _part(c))]
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    for d in dirs:
        for name in _module_files(key, w.text):
            path = pathlib.Path(here or "", d, name)
            if path.is_file():
                more = _file_read(shell_cmd.literal(str(path)), c, read, here, env)
                out, unknown = out + more[0], unknown + more[1]
    return out, unknown


def _search(
    c: shell_cmd.Cmd,
    names: Sequence[str],
    dirs: Sequence[shell_cmd.Word],
    read: _Text,
    env: dict[str, str],
) -> list[str] | None:
    """Return the directories an interpreter c looks for a module in first.

    `-I`'s (dirs), then each variable's (names, _value). None when one is computed, or
    set where the reader cannot follow it (`export`, a loop).
    """
    if any(not d.static for d in dirs):
        return None
    values = [_value(c, n, read, env) for n in names]
    if any(v is None for v in values):
        return None
    return [
        *(d.text for d in dirs),
        *(d for v in values if v for d in v.split(":") if d),
    ]


def _value(c: shell_cmd.Cmd, var: str, read: _Text, env: dict[str, str]) -> str | None:
    """Return the value of var a command c runs with: set on c or by the line before.

    Empty when the line sets it nowhere; None when computed, or set where the reader
    cannot follow it (`export`, a loop, after a part that may set any variable). c's
    own static arguments are data to c, never its environment (`gate.py -- 'V=x cmd'`):
    the raw span each was scanned from in the line is not searched. One with an
    expansion may assign (`${V=x}`), and one read from other text has no span there.
    """
    on = [v for n, v in c.assigns if n == var]
    if on:
        return on[-1].expand(env)
    if var in env:
        return env[var]
    if read.writes.blind:
        return None
    rest = read.command
    own = [w for w in c.words[1:] if w.static and w.source is read.command]
    for w in sorted(own, key=lambda w: w.start, reverse=True):
        rest = f"{rest[: w.start]} {rest[w.end :]}"
    return None if re.search(rf"(?<![\w$]){var}=", rest) else ""


def _set(c: shell_cmd.Cmd, var: str, read: _Text, env: dict[str, str]) -> bool:
    """Return whether a command c may run with var set (_value), to any value."""
    return _value(c, var, read, env) != ""


def _proxies(
    tools: list[shell_cmd.Cmd], c: shell_cmd.Cmd, read: _Text, env: dict[str, str]
) -> None:
    """Give the HTTP client among c's tools each PROXY_VARS variable c may run with.

    As its assigns, which outward.py reads: a value set (_value) as a static word, or
    a computed one where the reader cannot follow it (`export`, a part that may set
    any variable): that proxy may be any host. A forge CLI gets its FORGE_VARS so:
    the host or repository it acts on.
    """
    for tool in tools:
        name = program_name(tool.words[0].text)
        names = PROXY_VARS if name in HTTP_TOOLS else FORGE_VARS.get(name, ())
        for var in names:
            value = _value(c, var, read, env)
            if value is None:
                word = shell_cmd.Word()
                word.add("exp", f"${var}")
            elif not value:
                continue
            else:
                word = shell_cmd.literal(value)
            tool.assigns.append((var, word))


def _set_like(
    c: shell_cmd.Cmd, names: re.Pattern[str], read: _Text, env: dict[str, str]
) -> bool:
    """Return whether c may run with a variable whose name names matches set (_set)."""
    return bool(
        read.writes.blind
        or any(names.fullmatch(n) for n, _ in c.assigns)
        or any(names.fullmatch(n) for n in env)
        or re.search(rf"(?<![\w$])(?:{names.pattern})=", read.command)
    )


def _module_files(key: str, name: str) -> list[str]:
    """Return the file names, relative to a directory, a module name is loaded from."""
    if key == "perl":  # `-MFoo::Bar=x`, `-M-Foo`
        return [name.partition("=")[0].lstrip("-").replace("::", "/") + ".pm"]
    if key == "ruby":
        return [name if name.endswith(".rb") else name + ".rb"]
    if key == "node":
        return [name, name + ".js", name + "/index.js"]
    # `-m a.b.c` runs a/__init__.py and a/b/__init__.py first; c may be a package
    parts = name.split(".")
    inits = ["/".join(parts[:k]) + "/__init__.py" for k in range(1, len(parts) + 1)]
    base = "/".join(parts)
    return [*inits, base + ".py", base + "/__main__.py"]


def _inlined(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what the program an awk, php, lua, deno, bun or pwsh c runs names.

    A text read as an interpreter's body (_body_reading): nothing when it starts no
    process; else, and always pwsh's, word by word (_said), K7 when it may start a
    process, an awk pipe (AWK_PIPES) or a pwsh body's built command (PWSH_RUNS) too;
    K3 when computed, or encoded (pwsh's `-EncodedCommand`). A program file read as an
    interpreter's (_file_read), the program it reads on stdin as _stdin reads it. An
    option off its table is K4, and so are lua's and php's INJECTS (_injected) and an
    awk extension that exists (AWK_LOADS; one missing K1). An awk file is K7 as a body.
    """
    part = _part(c)
    name = c.name.lower().removesuffix(".exe")
    key = _injects_key(name)
    if key in ("lua", "php") and _injected(c, key, read, here, env):
        return [], [Unknown("K4", part)]
    got = _inline(c)
    if got.state == "idle":
        return [], []
    if got.state not in ("", "stdin"):
        return [], [Unknown("K4", part)]
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    extra = AWK_PIPES if name in AWKS else PWSH_RUNS
    loads = [v for opt, v in got.values if opt in AWK_LOADS]
    for w in got.files:
        if any(w is v for v in loads):
            kind = "K4" if w.static and _opens(w.text, here) else "K1"
            unknown.append(Unknown(kind, part))
            continue
        found = _file_read(w, c, read, here, env)
        text = shell_cmd.read_script(w, here) if name in AWKS and not found[1] else None
        if text is not None and (SPAWNS.search(text) or extra.search(text)):
            found = found[0], [Unknown("K7", part)]
        out, unknown = out + found[0], unknown + found[1]
    for r in _option_readings(c, _lang(c) or "", got.bodies, read.command, env):
        found = _body_reading(r, c, read, here)
        if r.text is not None and not found[1] and extra.search(r.text):
            found = found[0], [Unknown("K7", part)]
        out, unknown = out + found[0], unknown + found[1]
    if got.state == "stdin":
        found = _stdin(c, read, here, env)
        out, unknown = out + found[0], unknown + found[1]
    return out, unknown


class _Inline(NamedTuple):
    """What the words of a program outside INTERPRETERS run (_inline).

    bodies, its program texts, None for an encoded one; files, its program files;
    values, each valued option with its value; taken, the words that hold a body or
    file (a joined option's own word); end, where its other words start;
    state, "" for a program read so, "stdin" for one it reads on stdin, "idle" when it
    runs nothing, else the option the reader does not know; script, the word naming
    the package script bun runs (_task), its arguments from end on.
    """

    bodies: list[shell_cmd.Word | None]
    files: list[shell_cmd.Word]
    values: list[tuple[str, shell_cmd.Word]]
    taken: list[shell_cmd.Word]
    end: int
    state: str
    script: shell_cmd.Word | None = None


def _inline(c: shell_cmd.Cmd) -> _Inline:
    """Return what c's words run, read by its program's option table."""
    name = c.name.lower().removesuffix(".exe")
    words = c.words[1:]
    if name in AWKS:
        got = _options(INLINE_OPTIONS["awk"], words)
        # an include or a loaded extension leaves the first other word the program
        files = any(opt in AWK_PROGRAMS for opt, _ in got.values)
        program = not (got.bodies or files or got.state) and got.end < len(words)
        return got._replace(bodies=[words[got.end]]) if program else got
    if name in ("pwsh", "powershell"):
        return _pwsh(words)
    if name in ("php", "lua"):
        return _positional(name, words)
    if name in ("deno", "bun"):
        return _subcommand(name, words)
    return _Inline([], [], [], [], 0, "")


def _positional(name: str, words: Sequence[shell_cmd.Word]) -> _Inline:
    """Return what php's or lua's words run, its first other word its program file.

    With no body or file option: that word, or stdin for `-` and none. php's `-d` off
    PHP_DATA_INI is K4.
    """
    got = _options(INLINE_OPTIONS[name], words)
    for opt, v in got.values:
        key = v.text.partition("=")[0]
        if opt in ("-d", "--define") and not (v.static and key in PHP_DATA_INI):
            return got._replace(state=opt)
    if got.state or got.bodies or got.files:
        return got
    first = words[got.end] if got.end < len(words) else None
    if first is None or first.text == "-":
        return got._replace(state="stdin")
    return got._replace(files=[first])


def _subcommand(name: str, words: Sequence[shell_cmd.Word]) -> _Inline:
    """Return what deno's or bun's words run, by their subcommand.

    deno's `eval` body; deno's word after `run`, or a first word naming a program file
    (SCRIPT_FILE), its program file; bun's other word after `run` or first word its
    package script (script, read by _task). Any other subcommand (`deno task`, `bun
    test`) is K4; deno with none reads its program on stdin. A computed first word is
    left to the publisher check.
    """
    got = _options(INLINE_OPTIONS[name], words)
    rest = list(words[got.end :])
    # an install's scripts are read as an install's (_installs)
    installs = name == "bun" and bool(rest) and rest[0].text in INSTALLS["bun"]
    if got.state or got.bodies or (rest and not rest[0].static) or installs:
        return got
    if not rest:
        return got._replace(state="stdin") if name == "deno" else got
    sub = rest[0].text
    if sub in ("run", "eval"):
        return _run_word(name, sub, got, rest, len(words))
    if not SCRIPT_FILE.fullmatch(sub):
        if name == "deno" or sub in BUN_COMMANDS:
            return got._replace(state=sub)
        return got._replace(script=rest[0], end=len(words) - len(rest) + 1)
    return _program_file(got, rest[0])


def _run_word(
    name: str, sub: str, got: _Inline, rest: Sequence[shell_cmd.Word], count: int
) -> _Inline:
    """Return what deno's or bun's `run`/`eval` (sub) and the words after it run.

    got, what the words before it run; rest, sub and the words after it, the last
    rest of count words (_subcommand).
    """
    spec = INLINE_OPTIONS.get(f"{name} {sub}", INLINE_OPTIONS[name])
    more = _options(spec, rest[1:])
    got = got._replace(
        bodies=got.bodies + more.bodies,
        files=got.files + more.files,
        values=got.values + more.values,
        state=more.state,
    )
    rest = rest[1 + more.end :]
    if got.state or not rest:
        return got
    if sub == "eval":
        return got._replace(bodies=[*got.bodies, rest[0]])
    if name == "bun" and not SCRIPT_FILE.fullmatch(rest[0].text):
        return got._replace(script=rest[0], end=count - len(rest) + 1)
    return _program_file(got, rest[0])


def _program_file(got: _Inline, word: shell_cmd.Word) -> _Inline:
    """Return got with word the program file deno or bun runs (_subcommand)."""
    if any(opt == "--cwd" for opt, _ in got.values):  # a file the reader cannot find
        return got._replace(state="--cwd")
    return got._replace(files=[*got.files, word])


def _options(spec: _Opts, words: Sequence[shell_cmd.Word]) -> _Inline:
    """Return what a program's options run (spec), up to its first other word."""
    got = _Inline([], [], [], [], len(words), "")
    i = 0
    while i < len(words):
        w, t = words[i], words[i].text
        if t == "--" and w.static:
            return got._replace(end=i + 1)
        if not t.startswith("-") or t == "-":
            return got._replace(end=i)
        i += 1
        if not w.static:
            return got._replace(end=i, state=t)
        if spec.families is not None and spec.families.fullmatch(t):
            continue
        pairs = _cluster(spec.flags, t, grouped=True)
        if spec.long and pairs[0][0] == spec.long:  # `-W exec f`: `--exec f`
            value = pairs[0][1]
            if value is None and i < len(words):
                w, i = words[i], i + 1  # the word holding a joined value
                value = w.text
            pairs = _cluster(spec.flags, "--" + (value or ""), grouped=True)
        for opt, joined in pairs:
            state, i = _option(spec, (opt, joined), (w, words), i, got)
            if state is not None:
                return got._replace(end=i, state=state)
    return got._replace(end=i)


def _option(
    spec: _Opts,
    pair: tuple[str, str | None],
    at: tuple[shell_cmd.Word, Sequence[shell_cmd.Word]],
    i: int,
    got: _Inline,
) -> tuple[str | None, int]:
    """Read one option (pair, from the word at[0] of at[1]) into got, as _take does.

    The state it ends in, None to read on, and i.
    """
    opt, joined = pair
    word, words = at
    if opt in spec.idle:
        return "idle", i
    if (opt in spec.flags and joined is None) or opt in spec.maybe:
        return None, i
    if opt not in spec.valued | spec.bodies | spec.files or (
        joined is None and i >= len(words)
    ):
        return opt, i
    value = shell_cmd.literal(joined) if joined is not None else words[i]
    i += joined is None
    if opt in spec.bodies:
        got.bodies.append(value)
    elif opt in spec.files:
        got.files.append(value)
    if opt in spec.bodies | spec.files:
        got.taken.append(word if joined is not None else value)
    got.values.append((opt, value))
    return None, i


def _pwsh_kind(name: str) -> str | None:
    """Return the kind of the pwsh parameter a name (lower case) names, None for none.

    Its full name or an alias, else the one parameter it is a prefix of.
    """
    exact = [k for full, (k, a) in PWSH_PARAMETERS.items() if name in (full, *a)]
    kinds = exact or [
        k for full, (k, _) in PWSH_PARAMETERS.items() if full.startswith(name)
    ]
    return kinds[0] if name and len(kinds) == 1 else None


def _pwsh(words: Sequence[shell_cmd.Word]) -> _Inline:
    """Return what pwsh's words run, its parameters read as PWSH_PARAMETERS lists them.

    A body is the rest of its words (_pwsh_body); a file's directory set by
    `-WorkingDirectory` is one the reader cannot name (K4).
    """
    away = False
    i = 0
    while i < len(words):
        w = words[i]
        if not re.match(r"[-/]", w.text):
            return _pwsh_body(list(words[i:]), i)
        name, colon, joined = w.text[1:].partition(":")
        kind = _pwsh_kind(name.lower()) if w.static else None
        i += 1
        if kind is None or kind == "idle":
            return _Inline([], [], [], [], i, kind or w.text)
        if kind == "flag":
            continue
        value = shell_cmd.literal(joined) if colon else (words[i:] or [None])[0]
        i += not colon
        if value is None:
            return _Inline([], [], [], [], i, w.text)
        if kind == "body":
            return _pwsh_body([value, *words[i:]], i, w if colon else None)
        if kind in ("encoded", "file"):
            files = [value] if kind == "file" else []
            return _Inline(
                [None] if kind == "encoded" else [],
                files,
                [],
                [w if colon else value] if files else [],
                i,
                "-workingdirectory" if away and files else "",
            )
        away = away or kind == "away"
    return _Inline([], [], [], [], i, "")


def _pwsh_body(
    rest: list[shell_cmd.Word], end: int, word: shell_cmd.Word | None = None
) -> _Inline:
    """Return pwsh's body, the rest of its words (rest).

    One text when all are static, else the first computed one; word, the `-Command:`
    word holding its first.
    """
    taken = [word] if word is not None else []
    if not rest:
        return _Inline([], [], [], taken, end, "")
    if len(rest) == 1 or not all(x.static for x in rest):
        body = next((x for x in rest if not x.static), rest[0])
        return _Inline([body], [], [], taken, end, "")
    text = shell_cmd.literal(" ".join(x.text for x in rest))
    return _Inline([text], [], [], [*taken, *rest], end, "")


def _git_vars(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what GIT_RUN_VARS set on a git command c run, and the parts unread.

    Each read as a shell line, as its config key is (_git_config); computed, K3; set
    in the line where the reader cannot follow it to c (`export`), K4. A
    GIT_UNREAD_VARS one set on c or anywhere in the line is K4.
    """
    if c.name != "git" or shell_cmd.git_args(c) is None:
        return [], []
    on = dict(c.assigns)
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    if any(
        var in on or re.search(rf"(?<![\w$]){var}=", read.command)
        for var in GIT_UNREAD_VARS
    ):
        unknown.append(Unknown("K4", _part(c)))
    for var in GIT_RUN_VARS:
        found: tuple[list[shell_cmd.Cmd], list[Unknown]]
        if var in on:
            v = on[var]
            line = v.text if v.static else _filled([v], env, read.command)
            found = (
                ([], [Unknown("K3", _part(c))])
                if line is None
                else _walk(shell_cmd.events(line), read, here, dict(env))
            )
        elif re.search(rf"(?<![\w$]){var}=", read.command):
            found = [], [Unknown("K4", _part(c))]
        else:
            continue
        out, unknown = out + found[0], unknown + found[1]
    return out, unknown


def _git_config(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what git's own config options make a git command c run, and the unread.

    `-c alias.<n>=<v>` for c's subcommand n: a `!v` read as a shell line (run from the
    top of the work tree, which the reader does not know), any other v as git's words;
    a GIT_RUN_KEYS value as a shell line; a GIT_DATA_KEYS key runs nothing. A computed
    value is K3; any other key, and config passed in the environment (CONFIG_VARS), K4.
    """
    g = shell_cmd.git_args(c) if c.name == "git" else None
    if g is None:
        return [], []
    part = _part(c)
    if CONFIG_VARS.search(read.command):
        return [], [Unknown("K4", part)]
    opts, sub, args = g
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    for k, (opt, value) in enumerate(opts):
        if (pair := _config_pair(opt, value)) is None:
            continue
        key, said = pair
        alias = key.startswith("alias.")
        if (alias and key[6:] != (sub or "").lower()) or GIT_DATA_KEYS.fullmatch(key):
            continue
        found: tuple[list[shell_cmd.Cmd], list[Unknown]] = [], [Unknown("K4", part)]
        if re.search(r"[$`]", key) or said is None:
            found = [], [Unknown("K3", part)]
        elif alias and not said.startswith("!"):
            words = [shell_cmd.literal("git"), *_kept(opts, k), *shell_cmd.words(said)]
            found = _walk(
                shell_cmd.command_events([*words, *args]), read, here, dict(env)
            )
        elif alias or GIT_RUN_KEYS.fullmatch(key):
            line = said.removeprefix("!")
            there = None if alias else here
            found = _walk(shell_cmd.events(line), read, there, dict(env))
        out, unknown = out + found[0], unknown + found[1]
    return out, unknown


def _config_pair(
    opt: str, value: shell_cmd.Word | None
) -> tuple[str, str | None] | None:
    """Return the key (lower case) and value a git config option sets, None for none.

    The value None where the reader cannot see it: computed, or from the environment
    (`--config-env`); `-c key` alone sets it true.
    """
    if opt == "-c" and value is not None:
        key, eq, text = value.text.partition("=")
        return key.lower(), (text if eq else "true") if value.static else None
    if opt == "--config-env" and value is not None:
        return value.text.partition("=")[0].lower(), None
    if opt.startswith("--config-env="):
        return opt.removeprefix("--config-env=").partition("=")[0].lower(), None
    return None


def _kept(opts: shell_cmd.GitOptions, k: int) -> list[shell_cmd.Word]:
    """Return git's option words but the k-th: an alias read once ends its loop."""
    return [
        w
        for j, (opt, value) in enumerate(opts)
        if j != k
        for w in (shell_cmd.literal(opt), *([value] if value is not None else []))
    ]


def _git_shells(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what the lines git command c runs through a shell run, and the unread.

    Each line shell_cmd.git_options finds (`--upload-pack=…`, grep's `-O…`) is read
    as a shell line from the directory git's `-C` names; a computed one is K4, and
    so are an option it does not know and any word that may be one (_git_words).
    """
    g = shell_cmd.git_args(c) if c.name == "git" else None
    if g is None or (g[1] or "") not in shell_cmd.GIT_SHELL_OPTIONS:
        return [], []
    if (words := _git_words(g[1], g[2], env, read.command)) is None:
        return [], [Unknown("K4", _part(c))]
    lines, unread = shell_cmd.git_options(g[1], [t for t, _ in words])
    there = here
    for opt, value in g[0]:
        if opt == "-C" and value is not None:
            there = _dir_after(_cd(value), there)
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = [Unknown("K4", _part(c))] if unread else []
    for at, line in lines:
        if not words[at][1]:
            unknown.append(Unknown("K4", _part(c)))
            continue
        found = _walk(shell_cmd.events(line), read, there, dict(env))
        out, unknown = out + found[0], unknown + found[1]
    return out, unknown


def _git_words(
    sub: str | None, args: Sequence[shell_cmd.Word], env: dict[str, str], command: str
) -> list[tuple[str, bool]] | None:
    """Return a git subcommand's words as git may read them: (text, whether known).

    Before the `--` that ends its options (shell_cmd.git_options_end: none an option
    takes as its value), a computed word one static assignment fills is its value
    (_filled), and one whose text before its first expansion is empty or a dash may be
    any option (`"$O"` holding `--output=f`, `-"$F"` holding `-Ox`): None, unless that
    text is a whole `--option=`; after a `--` that only may end them, one with a dash
    there. Any other word is its text, known when static: `x$Y` is no option.
    """
    filled = [None if w.static else _filled([w], env, command) for w in args]
    texts = [w.text if v is None else v for w, v in zip(args, filled, strict=True)]
    may, end = shell_cmd.git_options_end(sub, texts)
    out: list[tuple[str, bool]] = []
    for i, (w, value) in enumerate(zip(args, filled, strict=True)):
        if w.static or i >= end:
            out.append((w.text, w.static))
        elif value is not None:
            out.append((value, True))
        elif _option_lead(w, dash=i > may):
            return None
        else:
            out.append((w.text, False))
    return out


def _option_lead(w: shell_cmd.Word, *, dash: bool) -> bool:
    """Return whether computed word w may be an option git reads (_git_words).

    Its text before the first expansion starts with a dash, or is empty (unless dash),
    and is no whole `--option=`; the computed rest's source text is never read for
    option letters.
    """
    lead = ""
    for kind, text in w.parts:
        if kind == "exp":
            break
        lead += text
    if not lead:
        return not dash
    return lead[0] == "-" and not (lead[:2] == "--" and "=" in lead)


class _Script(NamedTuple):
    """A package script a command runs (_pm_form): its name, the words it is given.

    where, the option word naming the directory package.json is looked for from, and
    exact, whether there only; bare, whether a missing script is no script form
    (`pnpm install`); state, "" or the option that makes it K4.
    """

    name: shell_cmd.Word
    args: list[shell_cmd.Word]
    where: shell_cmd.Word | None
    exact: bool
    bare: bool
    state: str


class _PmWords(NamedTuple):
    """A package manager's words as _pm_words reads them.

    pos, the index of each word that is no option; end, that of a `--` (else their
    count); where, the dirs option's value; unknown, the first option off the table,
    and at, how many words before it are no option; changing, the first changing one.
    """

    pos: list[int]
    end: int
    where: shell_cmd.Word | None
    unknown: str
    at: int
    changing: str


def _pm_words(spec: _Pm, words: Sequence[shell_cmd.Word]) -> _PmWords:
    """Return a package manager's words read by its option table (spec)."""
    got = _PmWords([], len(words), None, "", -1, "")
    i = 0
    while i < len(words):
        w, t = words[i], words[i].text
        if t == "--" and w.static:
            return got._replace(end=i)
        i += 1
        if not (w.static and t.startswith("-") and t != "-"):
            got.pos.append(i - 1)
            continue
        key, eq, value = t.partition("=")
        if key in spec.changing:
            got = got._replace(changing=got.changing or t)
        if key in spec.valued:
            v = shell_cmd.literal(value) if eq else words[i] if i < len(words) else None
            i += not eq
            got = got._replace(where=v) if key in spec.dirs else got
        elif key not in spec.flags | spec.changing and not got.unknown:
            got = got._replace(unknown=t, at=len(got.pos))
    return got


def _pm_form(spec: _Pm, words: Sequence[shell_cmd.Word]) -> _Script | None:
    """Return the package script a package manager's words run (spec), None for none.

    An option before the script's name the reader does not know may take that name as
    its value: K4, and so is a form with a `changing` option or subcommand. npm reads
    the options after the name as its own, passing the other words and those after
    `--`; the others pass every word after the name.
    """
    got = _pm_words(spec, words)
    pos, where = got.pos, got.where
    for k in (0, 1) if got.at == 0 else (0,):
        if k >= len(pos) or not words[pos[k]].static:
            return None
        sub = words[pos[k]].text
        if sub in spec.changing:
            return _Script(words[pos[k]], [], where, spec.exact, spec.bare, sub)
        at = k + (sub in spec.runs)
        if at >= len(pos) and sub in spec.runs:
            return None  # `npm run` lists the scripts
        if sub not in spec.runs and sub not in spec.named and not spec.bare:
            continue
        name = (
            shell_cmd.literal(spec.named[sub]) if sub in spec.named else words[pos[at]]
        )
        if spec.runs == PACKAGE_MANAGERS["npm"].runs:
            args = [words[p] for p in pos[at + 1 :]] + list(words[got.end + 1 :])
        else:
            args = [
                x for x in words[pos[at] + 1 :] if not (x.static and x.text == "--")
            ]
        state = got.changing or (got.unknown if got.at <= at else "")
        bare = spec.bare and sub not in spec.runs and sub not in spec.named
        return _Script(name, args, where, spec.exact and where is not None, bare, state)
    return None


def _package_json(start: str, *, exact: bool) -> pathlib.Path | None:
    """Return the package.json a package manager reads from start: there, or above."""
    d = pathlib.Path(start)
    return next(
        (
            p / "package.json"
            for p in ([d] if exact else [d, *d.parents])
            if (p / "package.json").is_file()
        ),
        None,
    )


def _scripts(
    c: shell_cmd.Cmd, form: _Script, read: _Text, here: str | None
) -> tuple[pathlib.Path, dict[str, object]] | Unknown | None:
    """Return the package.json a package script c runs (form) is read from, its scripts.

    K1 where there is none (None for a bare form: no script form), K6 where the line
    writes it or a PM_CONFIGS file beside it, where it starts or in the home; K5 for
    one that holds no JSON object; one with no object of scripts holds none.
    """
    part = _part(c)
    start = here if form.where is None else _dir_after(_cd(form.where), here)
    path = _package_json(start, exact=form.exact) if start else None
    if path is None:
        return None if form.bare else Unknown("K1", part)
    word = shell_cmd.literal(str(path))
    if _written(read, word, here, c)[0] or any(
        _written(read, shell_cmd.literal(str(pathlib.Path(d, n))), here, c)[0]
        for d in (path.parent, start or path.parent, _home("~"))
        for n in PM_CONFIGS
    ):
        return Unknown("K6", part)
    try:
        data = parse_json(shell_cmd.read_script(word, None) or "")
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return Unknown("K5", part)
    table = cast("dict[str, object]", data)
    scripts = table.get("scripts")
    return path, cast("dict[str, object]", scripts) if isinstance(scripts, dict) else {}


def _package(
    c: shell_cmd.Cmd, form: _Script, read: _Text, here: str | None
) -> tuple[list[shell_cmd.Cmd], list[Unknown]] | None:
    """Return what a package script c runs (form) runs, the unread; None for no script.

    Each of `pre<s>`, `<s>` with its words, `post<s>` read as a shell line in the
    package's directory (some tools run the first and last only, the reader reads
    them always). A computed name, or one package.json does not hold, is K5; a
    package.json missing, or past SCRIPT_DEPTH, K1; one the line writes, K6.
    """
    part = _part(c)
    if form.state:
        return [], [Unknown("K4", part)]
    found = _scripts(c, form, read, here)
    if found is None or isinstance(found, Unknown):
        return None if found is None else ([], [found])
    path, scripts = found
    s = form.name.text if form.name.static else None
    if s not in scripts:
        return None if form.bare and s is not None else ([], [Unknown("K5", part)])
    if read.depth >= SCRIPT_DEPTH:
        return [], [Unknown("K1", part, deep=True)]
    given = " ".join(shlex.quote(w.text) if w.static else '"$1"' for w in form.args)
    lines = [scripts.get(f"pre{s}"), f"{scripts[s]} {given}", scripts.get(f"post{s}")]
    return _script_lines(read, path, lines, part)


def _script_lines(
    read: _Text, path: pathlib.Path, lines: Sequence[object], part: str
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what a package.json's (path) script lines run, but None ones, the unread.

    Each a shell line in the package's directory; one that is no string is K5.
    """
    word = shell_cmd.literal(str(path))
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    for line in lines:
        if line is None:
            continue
        if not isinstance(line, str):
            return [], [Unknown("K5", part)]
        more = _nested(read, word, line, str(path.parent), part) or ([], [])
        out, unknown = out + more[0], unknown + more[1]
    return out, unknown


def _ignore_flag(words: Sequence[shell_cmd.Word]) -> tuple[bool | None, int | None]:
    """Return whether an install's options say to ignore scripts, and the value word.

    The last of `--ignore-scripts[=v]` (with a `true` or `false` word after it, that is
    its value) and `--no-ignore-scripts` wins, as npm reads them; a value other than
    `true` runs them. None when there is none: the variables decide (_installs).
    """
    flag: bool | None = None
    value_at: int | None = None
    for i, w in enumerate(words):
        if not w.static:
            continue
        key, eq, value = w.text.partition("=")
        if w.text == "--no-ignore-scripts":
            flag = False
        elif key == "--ignore-scripts" and eq:
            flag = value == "true"
        elif key == "--ignore-scripts":
            after = words[i + 1] if i + 1 < len(words) else None
            if after is not None and after.static and after.text in ("true", "false"):
                flag, value_at = after.text == "true", i + 1
            else:
                flag = True
    return flag, value_at


def _installs(
    c: shell_cmd.Cmd, name: str, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]] | None:
    """Return what an install c of a package manager (name) runs, the unread.

    None when c is none of its INSTALLS. The package's own LIFECYCLE scripts, read as
    a package script is (_scripts), npm's `test` too after INSTALL_TESTS, and so are
    each local package's its words name as files (`./a`, `file:a`, `~/a`): under
    `-g` only `-g` alone installs the package it runs in. None when told to ignore
    them (_ignores_scripts). A tarball (`p.tgz`) is K4, its scripts unread; a computed
    word K3; an option before the subcommand off the table, or one changing where it
    installs, K4. Registry packages' and dependencies' own scripts are not read.
    """
    words = c.words[1:]
    flag, value_at = _ignore_flag(words)
    if name == "bun":
        opts = _options(INLINE_OPTIONS["bun"], words)
        rest = words[opts.end :]
        where = next((v for opt, v in opts.values if opt == "--cwd"), None)
        state, exact = opts.state, False
    else:
        spec = PACKAGE_MANAGERS[name]
        got = _pm_words(spec, words)
        rest = [words[p] for p in got.pos if p != value_at]
        changing = "" if got.changing in ("-g", "--global") else got.changing
        state = changing or (got.unknown if got.at == 0 else "")
        where, exact = got.where, spec.exact and got.where is not None
    sub = rest[0].text if rest else ""
    if (rest and not rest[0].static) or sub not in INSTALLS[name]:
        return None
    globally = any(w.text in ("-g", "--global") for w in words)
    # each package word npm reads as a file names a local package, which runs its own
    # scripts (`./a`, `file:x`, `~/x`, `/x`, `C:x`), globally installed or not
    local = [
        w.text.removeprefix("file:")
        for w in rest[1:]
        if re.match(r"file:|[.]|~/|[/\\]|[a-zA-Z]:", w.text)
        or re.search(r"(?i)[.](?:tgz|tar[.]gz|tar)$", w.text)
    ]
    ignored = (
        flag
        if flag is not None
        else any(
            n in PM_IGNORE_SCRIPTS and (v.text if v.static else "") == "true"
            for n, v in c.assigns
        )
        or any(env.get(n) == "true" for n in PM_IGNORE_SCRIPTS)
    )
    # a computed word may be any option's value, or any package: unread beats ignored
    computed = not all(w.static for w in words)
    if not computed and ignored:
        return [], []
    part = _part(c)
    if computed or state:
        return [], [Unknown("K3" if computed else "K4", part)]
    if any(re.search(r"(?i)[.](?:tgz|tar[.]gz|tar)$", s) for s in local):
        return [], [Unknown("K4", part)]  # a tarball's package.json is not read
    # its own package, but under `-g` (where `--prefix` names the global directory)
    # only `-g` alone installs the one it runs in; each local package from there
    base = "" if globally or where is None else f"{where.text}/"
    forms = [
        *([(where, exact)] if not globally or len(rest) == 1 else []),
        *((shell_cmd.literal(s if s[:1] in "~/" else base + s), True) for s in local),
    ]
    ran: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    for at, only in forms:
        form = _Script(shell_cmd.literal(sub), [], at, only, bare=False, state="")
        found = _scripts(c, form, read, here)
        if found is None or isinstance(found, Unknown):
            unknown += [found] if found is not None else []
            continue
        if read.depth >= SCRIPT_DEPTH:
            return [], [Unknown("K1", part, deep=True)]
        path, scripts = found
        tests = ("pretest", "test", "posttest") if sub in INSTALL_TESTS else ()
        more = _script_lines(
            read, path, [scripts.get(s) for s in (*LIFECYCLE, *tests)], part
        )
        ran, unknown = [*ran, *more[0]], [*unknown, *more[1]]
    return ran, unknown


class _MakeArgs(NamedTuple):
    """What make's words name, as _make_args reads them.

    Its `-C` dirs, `-f` files, `-I` dirs, the variables they set (None where
    computed), its targets, whether the environment overrides the files' variables
    (`-e`); state, "" or "idle" or the option the reader does not know.
    """

    dirs: list[shell_cmd.Word]
    files: list[shell_cmd.Word]
    includes: list[shell_cmd.Word]
    values: dict[str, str | None]
    targets: list[shell_cmd.Word]
    env: bool
    state: str


def _make_args(words: Sequence[shell_cmd.Word]) -> _MakeArgs:
    """Return what make's words name, its options read by GNU make's table."""
    got = _MakeArgs([], [], [], {}, [], env=False, state="")
    options, i = True, 0
    while i < len(words):
        w, t = words[i], words[i].text
        i += 1
        if options and w.static and t == "--":
            options = False
        elif options and t.startswith("-") and t != "-":
            if not w.static:
                return got._replace(state=t)
            for pair in _cluster(MAKE_FLAGS, t, grouped=True):
                got, i = _make_option(pair, words, i, got)
                if got.state:
                    return got
        elif m := re.fullmatch(r"([A-Za-z_.][\w.-]*)(?:::?|[+?!])?=(.*)", t, re.DOTALL):
            got.values[m[1]] = m[2] if w.static else None
        else:
            got.targets.append(w)
    return got


def _make_option(
    pair: tuple[str, str | None],
    words: Sequence[shell_cmd.Word],
    i: int,
    got: _MakeArgs,
) -> tuple[_MakeArgs, int]:
    """Read one of make's options (pair: it, its joined value) into got; got and i.

    got's state set where the reading stops (_make_args); a value the next word
    words[i] unless joined, and a number there for `-j` and `-l`.
    """
    opt, joined = pair
    if opt in MAKE_IDLE:
        return got._replace(state="idle"), i
    if opt in MAKE_FLAGS and joined is None:
        return got._replace(env=got.env or opt in ("-e", "--environment-overrides")), i
    if opt in MAKE_MAYBE:
        number = i < len(words) and re.fullmatch(r"[\d.]+", words[i].text)
        return got, i + bool(
            joined is None and number and opt in ("-j", "-l", "--jobs")
        )
    if opt not in MAKE_VALUED or (joined is None and i >= len(words)):
        return got._replace(state=opt), i
    named = {"-C": got.dirs, "--directory": got.dirs, "-I": got.includes}
    named |= {"--include-dir": got.includes, "-f": got.files, "--file": got.files}
    named |= {"--makefile": got.files}
    named.get(opt, []).append(
        shell_cmd.literal(joined) if joined is not None else words[i]
    )
    return got, i + (joined is None)


class _Makefile:
    """The rules and variables a Makefile's text defines, as _make_parse reads them.

    rules, each target's prerequisites and recipe lines (unexpanded); goals, the
    targets in the order the rules name them; defs, each variable's operators and
    values; shells, each command a `$(shell …)` or `!=` runs; oneshell, whether a
    recipe runs as one script.
    """

    def __init__(self, given: _MakeArgs) -> None:
        """Start an empty reading, the variables the command line sets (given)."""
        self.given: _MakeArgs = given
        self.rules: dict[str, tuple[list[str], list[str]]] = {}
        self.goals: list[str] = []
        self.defs: dict[str, list[tuple[str, str]]] = {}
        self.shells: list[str] = []
        self.oneshell: bool = False
        self.overrides: dict[str, list[tuple[str, str]]] = {}

    def value(self, name: str) -> str | None:
        """Return a variable's value: the command line's, else one set by `=`/`:=`.

        An `override` definition's before both: make keeps it over the command line.
        Appended to with `+=` too; None for any other (set twice, `?=`, the
        environment's, an automatic variable): a computed word.
        """
        set_by = ("=", ":=", "::=", ":::=")
        defs = self.overrides.get(name)
        if defs is None:
            if name in self.given.values:
                return self.given.values[name]
            defs = self.defs.get(name, [])
            if self.given.env or not defs or defs[0][0] not in set_by:
                return "make" if name == "MAKE" and not defs else None
        elif defs[0][0] not in set_by:
            return None
        if any(op != "+=" for op, _ in defs[1:]):
            return None
        return " ".join(v for _, v in defs)

    def expand(self, text: str, depth: int = 0) -> str:
        """Return text with make's expansions read: a variable set once its value.

        `$$` a `$`; any other (a function, an automatic variable) MAKE_COMPUTED, a
        `$(shell …)` within noted in shells.
        """
        out: list[str] = []
        i = 0
        while i < len(text):
            if text[i] != "$" or i + 1 >= len(text):
                out.append(text[i])
                i += 1
                continue
            opening = text[i + 1]
            if opening == "$":
                out.append("$")
                i += 2
                continue
            if opening not in "({":
                out.append(self._ref(opening, depth))
                i += 2
                continue
            closing, j, level = ")" if opening == "(" else "}", i + 2, 1
            while j < len(text) and level:
                level += (text[j] == opening) - (text[j] == closing)
                j += 1
            out.append(self._ref(text[i + 2 : j - (not level)], depth))
            i = j
        return "".join(out)

    def _ref(self, inner: str, depth: int) -> str:
        """Return what one expansion's text (inner) reads as (expand)."""
        if depth > SCRIPT_DEPTH * 3:
            return MAKE_COMPUTED
        if re.fullmatch(r"[^\s:=,$(){}]+", inner):
            value = self.value(inner)
            return MAKE_COMPUTED if value is None else self.expand(value, depth + 1)
        m = re.fullmatch(r"(\S+)\s+(.*)", inner, re.DOTALL)
        function, args = (m[1], m[2]) if m else (inner, "")
        body = self.expand(args, depth + 1)  # a `$(shell …)` within runs too
        if function == "shell" and body not in self.shells:
            self.shells.append(body)
        return MAKE_COMPUTED


# What reads a Makefile an include names (_make_read): its name and the directive
# (`include`, else one whose file may be missing); its text, an Unknown, or None for
# an optional one missing.
_Load = Callable[[str, str], "str | Unknown | None"]


def _make_parse(text: str, mk: _Makefile, load: _Load) -> Unknown | bool:
    """Read a Makefile's text into mk; False where it cannot isolate entries.

    Its includes read in turn by load: an Unknown from it ends the reading.
    """
    if MAKE_UNREAD.search(text):
        return False
    lines = text.split("\n")
    current: list[str] = []
    k = 0
    while k < len(lines):
        line, k = lines[k], k + 1
        recipe = bool(current) and line.startswith("\t")
        while line.endswith("\\") and k < len(lines):
            more, k = lines[k], k + 1
            line = (
                line + "\n" + more.removeprefix("\t")
                if recipe
                else line[:-1] + " " + more.lstrip()
            )
        if recipe:
            for t in current:
                mk.rules[t][1].append(line[1:])
            continue
        line = re.sub(r"(?<!\\)#.*", "", line).strip()
        if not line:
            continue
        got = _make_line(line, mk, load)
        if not isinstance(got, list):
            return False if got is None else got
        current = got
    return True


def _make_line(line: str, mk: _Makefile, load: _Load) -> list[str] | Unknown | None:
    """Read a Makefile line other than a recipe's into mk: the targets a rule names.

    An Unknown from an include (_make_include); None where the reader cannot isolate
    the file's entries.
    """
    head, _, rest = line.partition(" ")
    if head in ("include", "-include", "sinclude"):
        return _make_include(rest, head, mk, load)
    if head in ("export", "unexport", "vpath", "undefine") and (
        not MAKE_ASSIGN.fullmatch(line) or head == "undefine"
    ):
        if head == "undefine":
            mk.defs.setdefault(rest.strip(), []).append(("?=", ""))
        return []
    if (m := MAKE_ASSIGN.fullmatch(line)) is not None:
        op = m[3]
        override = "override" in line[: m.start(2)].split()
        defs = mk.overrides if override else mk.defs
        defs.setdefault(m[2], []).append((op, m[4].strip()))
        if op in (":=", "::=", ":::="):
            _ = mk.expand(m[4])
        elif op == "!=":
            mk.shells.append(mk.expand(m[4]))
        return []
    return _make_rule(line, mk)


def _make_include(
    rest: str, how: str, mk: _Makefile, load: _Load
) -> list[str] | Unknown | None:
    """Read the Makefiles an include (how) names (rest) into mk (_make_line)."""
    for name in mk.expand(rest).split():
        got = load(name, how)
        if isinstance(got, Unknown):
            return got
        found = True if got is None else _make_parse(got, mk, load)
        if found is not True:
            return found if isinstance(found, Unknown) else None
    return []


def _make_rule(line: str, mk: _Makefile) -> list[str] | None:
    """Read a rule line into mk: the targets it names (_make_line).

    None for a pattern rule, a static pattern or a line with no `:`; a target's own
    variable read as one the reader cannot know.
    """
    targets, colon, after = line.partition(":")
    prereqs, _, inline = after.removeprefix(":").partition(";")
    if not colon or "%" in targets + prereqs or ":" in prereqs:
        return None
    if (m := MAKE_ASSIGN.fullmatch(prereqs.strip())) is not None:
        mk.defs.setdefault(m[2], []).append(("?=", ""))
        return []
    current = targets.removesuffix("&").split()
    mk.oneshell |= ".ONESHELL" in current
    mk.goals += current
    for t in current:
        rule = mk.rules.setdefault(t, ([], []))
        rule[0].append(prereqs)
        if inline.strip():
            rule[1].append(inline.strip())
    return current


def _make(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown], bool]:
    """Return what `make` c runs, the parts unread, and whether c may write unread.

    Each target's prerequisites' recipes, then its own, each line a shell line in the
    directory make runs in (`$(MAKE)` read as make there, one script deeper); the
    first target with no target given. A Makefile missing, or past SCRIPT_DEPTH, is K1,
    one the line writes K6 (_make_read); a target absent or computed K5. A file whose
    entries the reader cannot isolate (MAKE_UNREAD, a pattern rule) is word-read whole.
    A MAKE_UNREAD_VARS variable on its command line, or MAKE_ENV_VARS in its
    environment (_set), is K4.
    """
    part = _part(c)
    args = _make_args(c.words[1:])
    if (
        args.state
        or any(n in MAKE_UNREAD_VARS for n in args.values)
        or any(_set(c, v, read, env) for v in MAKE_ENV_VARS)
    ):
        return [], [] if args.state == "idle" else [Unknown("K4", part)], False
    if read.depth >= SCRIPT_DEPTH:
        return [], [Unknown("K1", part, deep=True)], False
    there = here
    for d in args.dirs:
        there = _dir_after(_cd(d), there)
    if there is None:
        return [], [Unknown("K1", part)], False
    mk = _Makefile(args)
    texts: list[str] = []
    got = _make_read(c, mk, texts, read, there)
    if isinstance(got, Unknown):
        return [], [got], False
    if not got:
        whole = re.sub(r"(?m)^\t[@+\-\s]*", "\t", "\n".join(texts))
        return text_commands(whole), [], True
    return (*_recipes(c, mk, args.targets, read, there), False)


def _make_read(
    c: shell_cmd.Cmd, mk: _Makefile, texts: list[str], read: _Text, there: str
) -> Unknown | bool:
    """Read the Makefiles make c reads in there into mk, each text into texts (_make).

    `-f`'s, else the first of GNUmakefile, makefile, Makefile; an include from there
    or `-I`'s directories. K1 for one missing (an optional include skipped) or
    computed; K6 for one the line writes, unless its text is in the line.
    """
    part = _part(c)

    def load(name: str, how: str) -> str | Unknown | None:
        """Return a Makefile's text (_Load)."""
        if MAKE_COMPUTED in name:
            return Unknown("K1", part)
        word = shell_cmd.literal(name)
        found, new = _written(read, word, there, c)
        if found and new is None:
            return Unknown("K6", part)
        dirs = [there, *(d.text for d in mk.given.includes if d.static)]
        text = next(
            (t for d in dirs if (t := shell_cmd.read_script(word, d)) is not None), None
        )
        if text is None and not found:
            return None if how != "include" else Unknown("K1", part)
        texts.append((new or "") + "\n" + (text or ""))
        return texts[-1]

    names = (
        list(mk.given.files)
        or [
            shell_cmd.literal(n)
            for n in ("GNUmakefile", "makefile", "Makefile")
            if (pathlib.Path(there) / n).is_file()
        ][:1]
    )
    if not names:
        return Unknown("K1", part)
    for w in names:
        got = load(w.text if w.static else MAKE_COMPUTED, "include")
        found = got if not isinstance(got, str) else _make_parse(got, mk, load)
        if isinstance(found, Unknown) or found is False:
            return found
    return True


def _recipes(
    c: shell_cmd.Cmd,
    mk: _Makefile,
    targets: Sequence[shell_cmd.Word],
    read: _Text,
    there: str,
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what make's targets run (_make): prerequisites first, each once."""
    part = _part(c)
    table: dict[str, tuple[list[str], list[str]]] = {}
    for raw, (prereqs, recipes) in mk.rules.items():
        for name in mk.expand(raw).split():
            rule = table.setdefault(name, ([], []))
            rule[0].extend(prereqs)
            rule[1].extend(recipes)
    goal = mk.value(".DEFAULT_GOAL") or next(
        (n for g in mk.goals for n in mk.expand(g).split() if n[0] != "." or "/" in n),
        None,
    )
    wanted = [t.text if t.static else MAKE_COMPUTED for t in targets] or [goal or ""]
    if any(t not in table for t in wanted):
        return [], [Unknown("K5", part)]
    lines: list[str] = []
    seen: set[str] = set()

    def visit(t: str) -> None:
        """Add the recipe lines target t runs, its prerequisites' first."""
        if t in seen:
            return
        seen.add(t)
        prereqs, recipes = table[t]
        for p in " ".join(mk.expand(x) for x in prereqs).split():
            # a computed prerequisite may name any target
            for q in table if MAKE_COMPUTED in p else [p] if p in table else []:
                visit(q)
        lines.extend(re.sub(r"^[@+\-\s]*", "", mk.expand(x)) for x in recipes)

    for t in wanted:
        visit(t)
    run = ["\n".join(lines)] if mk.oneshell else lines
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    for line in [*run, *mk.shells]:
        found = _nested(read, shell_cmd.literal("Makefile"), line, there, part)
        out, unknown = out + (found or ([], []))[0], unknown + (found or ([], []))[1]
    return out, unknown


def _task(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown], bool] | None:
    """Return what a task runner c runs, the unread, and whether c may write unread.

    A make target (_make), a package script of the npm family or bun (_package) or an
    install's own scripts (_installs); None when c runs neither. A package manager
    run with a PM_ENV variable set (_set_like) is K4.
    """
    if c.name in ("make", "gmake"):
        return _make(c, read, here, env)
    name = c.name.lower().removesuffix(".exe")
    if name not in PACKAGE_MANAGERS and name != "bun":
        return None
    if _set_like(c, PM_ENV, read, env):
        return [], [Unknown("K4", _part(c))], False
    if (installs := _installs(c, name, read, here, env)) is not None:
        return (*installs, True)  # it writes the packages it installs
    if c.name in PACKAGE_MANAGERS:
        form = _pm_form(PACKAGE_MANAGERS[c.name], c.words[1:])
    elif (
        c.name.lower().removesuffix(".exe") == "bun"
        and (got := _inline(c)).script is not None
    ):
        cwd = next((v for opt, v in got.values if opt == "--cwd"), None)
        rest = list(c.words[1 + got.end :])
        form = _Script(got.script, rest, cwd, exact=False, bare=False, state="")
    else:
        return None
    found = _package(c, form, read, here) if form is not None else None
    return None if found is None else (*found, False)


def _pre(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what a PROGRAM_OPTIONS value runs, read as a command (`rg --pre X`).

    A computed `--pre=…` value is K3, as a computed command name is; a SEARCH_ENV
    variable set for c (_set) is K4.
    """
    ran: list[shell_cmd.Cmd] = []
    unknown = [
        Unknown("K4", _part(c))
        for v in SEARCH_ENV.get(c.name, ())
        if _set(c, v, read, env)
    ][:1]
    options = PROGRAM_OPTIONS.get(c.name)
    if options is None:
        return [], unknown
    words = c.words
    for i, w in enumerate(words[1:], 1):
        if w.text == "--":
            break
        name, eq, value = w.text.partition("=")
        prefix = c.name != "rg" and re.match(r"--.", name) is not None
        if not (
            name in options or (prefix and any(o.startswith(name) for o in options))
        ):
            continue
        if not eq:
            if i + 1 >= len(words):
                continue
            program = words[i + 1]
        elif not w.static:
            unknown.append(Unknown("K3", _part(c)))
            continue
        else:
            program = shell_cmd.literal(value)
        more, unread, _ = _cmd(shell_cmd.Cmd([], [program]), read, here, env)
        ran, unknown = [*ran, *more], [*unknown, *unread]
    return ran, unknown


def _blinds(c: shell_cmd.Cmd) -> bool:
    """Return whether c may set a variable the reader cannot name (_Writes.blind).

    `printf -v`, a declaration whose name is computed (`export "$V=x"`), or a name
    reference (`declare -n`).
    """
    args = c.words[1:]
    if c.name == "printf":
        for w in args:
            if w.text == "--" or not w.text.startswith("-"):
                return False
            if w.text.startswith("-v"):
                return True
        return False
    declares = ("export", "declare", "typeset", "local", "readonly")
    return c.name in declares and any(_blind_word(c.name, w) for w in args)


def _blind_word(name: str, w: shell_cmd.Word) -> bool:
    """Return whether a declaration's word w is `-n` or names its variable computed.

    name is the declaration's program: `export -n` unexports, naming no reference.
    """
    if w.static and w.text.startswith("-"):
        return "n" in w.text[1:] and name != "export"
    for kind, s in w.parts:
        if kind == "exp":
            return True
        if "=" in s:
            return False
    return False


def _launched(c: shell_cmd.Cmd) -> list[Unknown]:
    """Return K3 when a LAUNCHERS program c may run a command its words compute."""
    return [Unknown("K3", _part(c))] if launch_words(c)[0] else []


def launch_words(c: shell_cmd.Cmd) -> tuple[bool, frozenset[int]]:
    """Return whether LAUNCHERS program c may run a command its words compute, values.

    The values: the index in c.words of each computed launcher option value before
    its program. A computed word where a LAUNCH_SUBCOMMANDS program's subcommand is
    (before any word but an option) may be the one that launches. After the one that
    launches (from the first word, for a program that has none), a computed word may
    be the program's name or its path (`./$X`, `$D/run`), unless it is the value of a
    LAUNCH_VALUED option: the word after one (`-v $PWD:/a`, `-e K=$V`) or one attached
    to it (`--env=K=$V`). Once LAUNCH_ARGS words that are neither options nor values
    have passed, or `--`, every computed word is the program's: `docker run img node
    -e $X`.
    """
    name = program_name(c.words[0].text) if c.words else ""
    subs = LAUNCHERS.get(name)
    if subs is None:
        return False, frozenset()
    valued = LAUNCH_VALUED.get(name, frozenset())
    started, named, args = not subs, False, 0
    values: set[int] = set()
    before: shell_cmd.Word | None = None
    for i, w in enumerate(c.words[1:], 1):
        last, before = before, w
        value = last is not None and last.static and last.text in valued
        if w.static:
            positional = not (w.text.startswith("-") or value)
            if not started:
                started, named = w.text in subs, named or positional
            elif w.text == "--":
                args = LAUNCH_ARGS.get(name, 1)
            else:
                args += positional
            continue
        head = w.parts[0][1] if w.parts and w.parts[0][0] != "exp" else ""
        value |= head.partition("=")[0] in valued and "=" in head
        if (not (started or named or value) and name in LAUNCH_SUBCOMMANDS) or (
            started and (args >= LAUNCH_ARGS.get(name, 1) or not value)
        ):
            return True, frozenset(values)
        if value and started:
            values.add(i)
    return False, frozenset(values)


def _coverage_run(c: shell_cmd.Cmd) -> tuple[shell_cmd.Cmd | None, int, str]:
    """Return the Python command a `coverage run` c runs as, where it starts, the state.

    `coverage run [options] [-m] <program> [args]` (or `python3 -m coverage run …`)
    runs as `python3 [-m] <program> [args]` does, from c's word at the index returned;
    the state "" when read so, "idle" when it runs nothing, "command_line" when it
    names no program (it runs its config's), else the option off COVERAGE_RUN. None
    for any other command, or one naming no program.
    """
    name = program_name(c.words[0].text) if c.words else ""
    lead = (
        2
        if INTERPRETERS.fullmatch(name)
        and _interp_key(name) == "python"
        and [w.text if w.static else None for w in c.words[1:3]] == ["-m", "coverage"]
        else 0
    )
    words = c.words[1 + lead :]
    if not words or (name != "coverage" and not lead):
        return None, 0, ""
    if not (words[0].static and words[0].text == "run"):
        return None, 0, ""
    got = _options(COVERAGE_RUN, words[1:])
    start = 2 + lead + got.end
    if got.state or start >= len(c.words):
        return None, start, got.state or "command_line"
    module = any(
        w.static and re.fullmatch(r"-[aLpm]*m[aLpm]*|--module", w.text)
        for w in c.words[2 + lead : start]
    )
    flag = [shell_cmd.literal("-m")] if module else []
    words = [shell_cmd.literal("python3"), *flag, *c.words[start:]]
    return shell_cmd.Cmd(c.assigns, words), start, ""


def _covered(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what `coverage run` c runs: its program, read as Python's (_interpreted).

    An option off COVERAGE_RUN, no program or a COVERAGE_ENV variable set is K4
    (_coverage_run, _set); a COVERAGE_CONFIGS file where it runs that the line may
    write, K6: a config may import plugins.
    """
    python, _, state = _coverage_run(c)
    if state == "idle" or (python is None and not state):
        return [], []
    if state or any(_set(c, v, read, env) for v in COVERAGE_ENV):
        return [], [Unknown("K4", _part(c))]
    if any(
        _written(
            read,
            shell_cmd.literal(str(pathlib.Path(here or "", n))),
            here,
            c,
            config=True,
        )[0]
        for n in COVERAGE_CONFIGS
    ):
        return [], [Unknown("K6", _part(c))]
    return ([], []) if python is None else _interpreted(python, read, here, env)


def _each(
    variants: Sequence[shell_cmd.Cmd],
    read: _Text,
    here: str | None,
    env: dict[str, str],
) -> tuple[list[shell_cmd.Cmd], list[Unknown], str | None]:
    """Return what each variant of one command runs (_one), and the dir after.

    The dir is the one every variant leaves, None where they differ.
    """
    ran: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    dirs: set[str | None] = set()
    for v in variants:
        more = _one(v, read, here, env)
        ran, unknown = [*ran, *more[0]], [*unknown, *more[1]]
        dirs.add(more[2])
    return ran, unknown, dirs.pop() if len(dirs) == 1 else None


def _cmd(
    event: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown], str | None]:
    """Return a simple command's commands, the parts unread, and the dir after.

    Read once for each way the line's static values fill it (_variants, _one).
    """
    return _each(_variants(event, env, read), read, here, env)


def _one(
    event: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown], str | None]:
    """Return one filled command's commands, the parts unread, and the dir after.

    A script it runs by path is read in turn (_nested), what sudo, su, ssh or `uv run`
    runs by their grammar (_runner), a shell or `eval` it runs through another runner
    too (_runs). A computed name or git subcommand is K3; with tri a
    path that cannot be opened is K1 (_by_path), a package runner's or container's
    computed command K3 (_launched), an interpreter's program is read (_interpreted,
    `coverage run`'s too: _covered) and so are git's config options (_git_config),
    and a command that may write a file makes each script run after it K6 (_written).
    """
    c = _resolve(event, env, read)
    if c is None:
        return [], [Unknown("K3", _part(event))], here
    if isinstance(c, list):
        return c, [], here
    script, text = _script(c, here, read.depth)
    by_path = script if script is not None and "/" in script.text else None
    if (more := _rewritten(read, by_path, text, here, c)) is not None:
        return *more, here
    if (more := _nested(read, script, text, here, _part(c))) is not None:
        return *more, here
    depth = SCRIPT_DEPTH - read.depth
    tools = _tools(c, tri=read.tri, text=read.command, depth=depth, bodies=read.bodies)
    _proxies(tools or [], c, read, env)
    runner = _runner(c, read, here, env)
    ran, unknown = runner if runner is not None else _runs(c, read, here, env)
    if tools is None:
        unknown = [Unknown("K3", _part(c)), *unknown]
    if read.tri:
        if _blinds(c):
            read.writes.blind.append(_part(c))
        unknown = [*_by_path(c, here, read.depth), *_launched(c), *unknown]
        task = _task(c, read, here, env)
        empty: tuple[list[shell_cmd.Cmd], list[Unknown]] = ([], [])
        for more in (
            _interpreted(c, read, here, env),
            _covered(c, read, here, env),
            _inlined(c, read, here, env),
            _git_config(c, read, here, env),
            _git_shells(c, read, here, env),
            _git_vars(c, read, here, env),
            task[:2] if task is not None else empty,
            _pre(c, read, here, env),
        ):
            ran, unknown = [*ran, *more[0]], [*unknown, *more[1]]
        # after its own program was read: it runs that one; a task runner's recipes
        # and scripts were walked, their writes counted there
        if (task is None or task[2]) and _may_write(c, here, env, read.command):
            _writer(c, read, here, env)
    else:
        ran = [*ran, *_spawned(c, read, here, env)]
    return [*(tools or []), *ran], unknown, _dir_after(c, here)


def _spawned(
    c: shell_cmd.Cmd, read: _Text, here: str | None, env: dict[str, str]
) -> list[shell_cmd.Cmd]:
    """Return the commands the spawn calls of c's interpreter bodies run.

    Read without tri, for the commit and config checks (bash_commands): a literal spawn
    call in a body is the command it runs (spawn_readings, _spawn_lines).
    """
    readings = spawn_readings(c, read.command, env=env)
    return [x for r in readings for x in _spawn_lines(r, read, here)[0]]


def _unread(
    e: shell_cmd.Opaque, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return what the tri reading makes of text a shell runs from no readable file.

    A script it cannot open is K1 (`deep` past SCRIPT_DEPTH), a `<(…)` one K2. An
    `eval` (a `trap` action, a `mapfile` callback) or shell `-c` body filled by one
    assignment is read (_filled), else K3. A
    shell's stdin fed static text runs that text as its script, else K2. A wrapper
    option the reader does not know (`env --frobnicate`) is K4; any other (an alias of
    a command list) K3.
    """
    part = _part(e)
    if e.script is not None:
        if any(k == "exp" and s == "<(…)" for k, s in e.script.parts):
            return [], [Unknown("K2", part)]
        deep = e.script.static and read.depth >= SCRIPT_DEPTH
        return [], [Unknown("K1", part, deep=deep)]
    shell = e.shell is not None
    evaluated = e.evaluated_by is not None
    if e.option is None and (
        evaluated or (shell and e.words and not e.words[0].static)
    ):
        body = e.words if evaluated else e.words[:1]
        filled = _filled(body, env, read.command)
        text = filled if filled is not None or not evaluated else _visible(body)
        if text is None:
            return [], [Unknown("K3", part)]
        ran, unknown = _walk(shell_cmd.events(text), read, here, dict(env))
        # what is visible of a string not filled is read beside its K3
        return ran, unknown if filled is not None else [Unknown("K3", part), *unknown]
    if e.option is None and shell and e.fed_text is not None:
        fed = _nested(read, shell_cmd.literal("-"), e.fed_text, here, part)
        return fed or ([], [])
    kind = "K4" if e.option is not None else "K2" if shell else "K3"
    return [], [Unknown(kind, part)]


def _opaque(
    e: shell_cmd.Opaque, read: _Text, here: str | None, env: dict[str, str]
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return the commands of text a shell runs and the parts unread.

    A script read in turn; one the reader cannot see adds a Body when computed
    (_body_of), or with tri is its class (_unread).
    """
    script, text = _script(e, here, read.depth)
    if (more := _rewritten(read, script, text, here, e)) is not None:
        return more
    if (more := _nested(read, script, text, here, _part(e))) is not None:
        return more
    if read.tri:
        return _unread(e, read, here, env)
    body = _body_of(e, read.command)
    return [body] if body else [], [Unknown("K3", _part(e))]


def _walk(  # noqa: PLR0913 - the line is the one place a part's offset is known
    found: Sequence[shell_cmd.Event],
    read: _Text,
    cwd: str | None,
    env: dict[str, str],
    *,
    text: str | None = None,
    line: str | None = None,
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return the commands of the events found, and each part that could not be read.

    A part that cannot be read leaves the rest read: dropped whole to the word reader,
    which reads no script, `echo ls | bash; bash pub.sh` passed its publish. text, the
    text found when no part of it runs twice: its targets are read past a `cd` and
    filled by its assignments (_targets). line, the Bash line the events are the
    line's own of: each part an event reads takes the event's offset there (line_at),
    so a part read from a script keeps its call's place.
    """
    out: list[shell_cmd.Cmd] = []
    unknown: list[Unknown] = []
    if read.tri:  # every redirect of the text, before any part of it runs
        at = read.writes.where[-1]
        read.writes.targets.extend(_targets(found, cwd, at, text=text))
    # each shell's directory, where a script path is read from: None after a `cd` to a
    # computed path or a sourced script the reader cannot see
    dirs = [cwd]
    for kind, event in found:
        if kind == "open":
            dirs.append(dirs[-1])
            continue
        if event is None:  # a subshell's close
            dirs = dirs[:-1] or dirs
            continue
        where = read.writes.where
        where.append((*where[-1], *event.at))
        read.writes.walked.add(id(event))
        try:
            if isinstance(event, shell_cmd.Cmd):
                ran, missed, dirs[-1] = _cmd(event, read, dirs[-1], env)
            else:
                ran, missed = _opaque(event, read, dirs[-1], env)
                if missed and event.sourced:
                    dirs[-1] = None
                if event.sourced:
                    # a sourced file may set any variable: none assigned before it fills
                    # alone, each may hold a value the reader cannot name too
                    read.unfilled.update(env, read.fills)
                    env.clear()
                    read.writes.blind.append(_part(event))
        finally:
            _ = where.pop()
        if line is not None:
            ran, missed = _stamped(ran, missed, _event_offset(event, line))
        out += ran
        unknown += missed
    return out, unknown


def _event_offset(e: shell_cmd.Cmd | shell_cmd.Opaque, command: str) -> int | None:
    """Return the least start of an event's words read from command, None when none is.

    Its assignments' and its own words, and an opaque event's script word.
    """
    words = [w for _, w in e.assigns] + e.words
    if isinstance(e, shell_cmd.Opaque) and e.script is not None:
        words.append(e.script)
    return min((w.start for w in words if w.source == command), default=None)


def _stamped(
    cmds: list[shell_cmd.Cmd], unknown: list[Unknown], at: int | None
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return cmds and unknown with each one's line_at set to at."""
    for c in cmds:
        c.line_at = at
    return cmds, [u._replace(line_at=at) for u in unknown]


def _lines(
    command: str,
    cwd: str | None,
    depth: int,
    *,
    tri: bool,
    within: _Text | None = None,
) -> Reading | None:
    """Return the reading of a command, None when the reader or the walk fails on it.

    within, the reading it is part of, whose written and writes (_Text) it shares: the
    command's own writes are added, a name both write read as the texts of both. Where
    a loop, a function or a repeating runner may run a part again after a later one
    (_repeats: `for …; do bash ./p.sh; cp …; done`, `xargs sh -c 'bash ./p.sh; echo x >
    "$F"'`), a script it read from disk is K6 if another part may write;
    and so is one a later writer may run beside (_at_once). A tri reading of a whole
    line (read_line's) nested deeper than the reader or the walk recurses raises
    RecursionError instead, for read_line to read it flat.
    """
    deep = tri and within is None
    if (found := _read(command, deep=deep)) is None:
        return None
    written = {} if within is None else within.written
    writes = (
        _Writes([], [], [], [], [()], [], set(), [], [], [])
        if within is None
        else within.writes
    )
    try:
        for name, text in _writes(command).items():
            old = written.get(name)  # a first write's text starts the file's (APPENDED)
            joined = None if old is None or text is None else old + "\n" + text
            written[name] = text if name not in written else joined
        runs, writers = len(writes.runs), len(writes.writers)
        later, named = len(writes.later), len(writes.named)
        caps = [argflow.FILL_MAX, argflow.PROOF_MAX]
        bodies = caps if within is None else within.bodies
        read = _Text(command, depth, written, writes, {}, set(), {}, bodies, tri)
        # the command's own `NAME=value` assignments (`G=gh; $G pr merge 5`)
        repeats = _repeats(command, found)
        cmds, unknown = _walk(
            found,
            read,
            cwd,
            {},
            text=None if repeats else command,
            line=command if within is None else None,
        )
        if tri and repeats:
            # run again, a part may run after any writer: one of names too
            others = [*writes.writers[writers:], *(p for p, _ in writes.named[named:])]
            unknown += [
                Unknown("K6", part)
                for part in writes.runs[runs:]
                if len(others) > others.count(part) or others.count(part) > 1
            ]
            unknown += [Unknown("K6", part) for part in writes.later[later:]]
        if tri and within is None:
            unknown += _at_once(writes.order)
            more = _unseen(command, found, writes.covered, unknown)
            cmds, unknown = cmds + more[0], unknown + more[1]
    except RecursionError:
        if deep:
            raise
        return None
    except Exception:  # noqa: BLE001 — a part the walk fails on leaves the line unread
        return None
    return Reading(cmds, unknown)


def _unseen(
    command: str,
    found: Sequence[shell_cmd.Event],
    covered: Sequence[tuple[str, str, str, shell_cmd.Cmd]],
    unknown: Sequence[Unknown],
) -> tuple[list[shell_cmd.Cmd], list[Unknown]]:
    """Return the word reading of each covered body whose output something may run.

    A body read as starting no process, or only its calls, is read word by word
    (_said) unless its interpreter starts the line (_lone): a part before it, a pipe,
    `&`, redirect or substitution may run what it prints or change what its name runs.
    Every one is read so where the line runs unseen text: a script it cannot open
    (K1), a shell fed a program's output (K2), a computed body (K3) or one a writer
    may change (K6). Each part read takes its interpreter's offset in the line.
    """
    unseen = any(u.kind in ("K1", "K2", "K3", "K6") for u in unknown)
    out: list[shell_cmd.Cmd] = []
    more: list[Unknown] = []
    for text, part, lang, c in covered:
        if unseen or not _lone(c, found, command):
            said = _said(text, part, lang)
            cmds, missed = _stamped(*said, _event_offset(c, command))
            out, more = out + cmds, more + missed
    return out, more


def _lone(c: shell_cmd.Cmd, found: Sequence[shell_cmd.Event], command: str) -> bool:
    """Return whether c starts the line: one Python interpreter, by its bare name.

    The line, command, starts with c (_starts_line): no group, subshell, `!`, `time`
    or substitution; no assignment, wrapper or computed word. Its words are
    LONE_PYTHON, LONE_OPTIONS, then `-c` and the body, or `-` with one quoted heredoc
    as its only stdin; its other redirects are LONE_REDIRECTS.
    """
    if not _starts_line(c, found, command):
        return False
    if c.at[0][0].background or c.after or c.assigns or c.via or c.loose:
        return False
    if not all(w.static and not w.subs for w in c.words):
        return False
    argv = c.argv
    heredocs = [w for op, w in c.redirects if op in ("<<", "<<-")]
    if argv[-2:-1] == ["-c"]:
        options, fed = argv[1:-2], not heredocs
    elif argv[-1:] == ["-"]:
        options = argv[1:-1]
        fed = len(heredocs) == 1 and not heredocs[0].expands
    else:
        return False
    return (
        fed
        and LONE_PYTHON.fullmatch(argv[0]) is not None
        and set(options) <= LONE_OPTIONS
        and all(
            (str(op), op.fd, w.text) in LONE_REDIRECTS
            for op, w in c.redirects
            if op not in ("<<", "<<-")
        )
    )


def _starts_line(
    c: shell_cmd.Cmd, found: Sequence[shell_cmd.Event], command: str
) -> bool:
    """Return whether c is the line's first part, and no later part may see its output.

    c is the first event of the line, command, at its top level with nothing before
    it. Every later part follows `;`, `&&`, `||` or a newline: no part of the line is
    piped or backgrounded, so none reads what c prints; and no text outside c's words
    and heredoc bodies may rebind a name (shell_cmd.REDEFINES).
    """
    if not found or found[0][1] is not c or len(c.at) != 1:
        return False
    if any(e.at and (e.at[0][1] > 0 or e.at[0][0].background) for _, e in found if e):
        return False
    first = c.words[0]
    return not (
        first.source != command
        or command[: first.start].strip()
        or shell_cmd.REDEFINES.search(_outside(c, command))
    )


def _outside(c: shell_cmd.Cmd, command: str) -> str:
    """Return command with c's words and the bodies of c's heredocs cut out.

    A body not found as written in the line stays in.
    """
    out = command
    for w in sorted(c.words, key=lambda w: w.start, reverse=True):
        if w.source == command:
            out = out[: w.start] + " " + out[w.end :]
    for _, w in c.redirects:
        if w.heredoc:
            out = out.replace(w.heredoc, " ", 1)
    return out


def _repeats(command: str, found: Sequence[shell_cmd.Event]) -> bool:
    """Return whether a part of command may run again, or later than it is read.

    A loop, a function or alias, or a command of the line found that runs its body
    once per input or interval (REPEATERS, find's FIND_RUNS): a write later in that
    body comes before the body's next run.
    """
    loops = {"for", "while", "until", "select"}
    return bool(
        shell_cmd.REDEFINES.search(command)
        or any(w.text in loops for w in shell_cmd.words(command))
        or any(
            isinstance(e, shell_cmd.Cmd)
            and (
                e.name in REPEATERS
                or (e.name == "find" and any(t in FIND_RUNS for t in e.argv))
            )
            for _, e in found
        )
    )


def _at_once(order: Sequence[tuple[str, bool, shell_cmd.At]]) -> list[Unknown]:
    """Return a K6 for each script run that a writer after it may run beside (order).

    Walk order holds for `;`, `&&`, `||` and newlines only: the parts of a pipeline,
    and a part run with `&` and every part after it, run at once.
    """
    out: list[Unknown] = []
    for k, (part, writes, at) in enumerate(order):
        if not writes and any(w and _beside(at, by) for _, w, by in order[k + 1 :]):
            out.append(Unknown("K6", part))
    return out


def _beside(run: shell_cmd.At, writer: shell_cmd.At) -> bool:
    """Return whether a part (writer) after a run in the walk may run while it runs.

    Where their places part (shell_cmd.At): two places of one pipeline, or a run in a
    pipeline that runs in the background there or below. A part inside the other's
    run (a script's own lines) runs after it starts, as walked.
    """
    for d, ((p, i), (q, j)) in enumerate(zip(run, writer, strict=False)):
        if p is not q or i != j:
            return p is q or any(x.background for x, _ in run[d:])
    return False


def bash_commands(
    command: str, cwd: str | None = None, depth: int = 0
) -> list[shell_cmd.Cmd] | None:
    """Return each `git`, `gh`, `glab` and PUBLISHERS command the Bash command runs.

    Each is read from that word on (`sudo git commit`), as bash reads the command
    (shell_cmd.py): regexes over the text missed wrapped and quoted forms and
    backtracked for 36 s on a long line. A script file it runs is read in turn, three
    deep. A part that cannot be read — stdin or an unreadable script fed to a shell, a
    computed `bash -c` or `eval`, a computed git subcommand — adds the command's words
    (text_commands), and a computed body a Body (_body_of); None when the reader fails
    on the command (nesting too deep) or a part of the walk raises: the caller then
    reads the words, where a raise once read as no command at all. A computed
    command name the command's own assignments do not fill (`$PY -m pytest`) has only
    its own words read so: read with the whole text, a commit message naming `gh release
    create` beside it was held.
    """
    if (found := _lines(command, cwd, depth, tri=False)) is None:
        return None
    return found.cmds + text_commands(command) if found.unknown else found.cmds


def read_line(command: str, cwd: str | None = None) -> Reading:
    """Return the commands a Bash line runs and each part of it the reader cannot read.

    Read as bash_commands reads it, but a part it cannot read is named with its class
    (Unknown) instead of sending the line to the word reader, which held nothing
    without a visible verb (`bash pub.sh`). Never raises: a line the reader or the walk
    fails on is K8, whole; one nested deeper than they recurse, or holding more extra
    readings than the scan reads (shell_cmd.TooManyReadingsError), is also read flat
    (flat_commands), so an outward command anywhere in it is still found.
    """
    whole = Unknown("K8", " ".join(command.split()))
    try:
        found = _lines(command, cwd, 0, tri=True)
    except RecursionError as e:
        many = isinstance(e, shell_cmd.TooManyReadingsError)
        flat = whole._replace(flat=shell_cmd.flat_texts(command), readings=many)
        origin = FLAT_READINGS if many else FLAT_ORIGIN
        return Reading(flat_commands(command, origin), [flat])
    return Reading([], [whole]) if found is None else found


# The origin a command read from a line too deep to read names (flat_commands).
FLAT_ORIGIN = "read flat: the line is nested too deep to read"
# The origin one read from a line holding too many readings names.
FLAT_READINGS = "read flat: too many readings"


def flat_commands(command: str, origin: str = FLAT_ORIGIN) -> list[shell_cmd.Cmd]:
    """Return each command text_commands finds (_word_runs) in the line's flat words.

    For a line nested deeper than the reader recurses (shell_cmd.flat_words). Each is
    read loosely and names origin.
    """
    found = _word_runs(shell_cmd.flat_words(command), 0)
    for c in found:
        c.origin = origin
    return found


def text_commands(command: str) -> list[shell_cmd.Cmd]:
    """Return each git, HOSTS, PUBLISHERS, RELEASERS and HTTP_TOOLS command in text.

    Text the reader cannot follow.

    Read word by word: from that word to the next such word (a publisher's: to the next
    HOSTS word), at most 40 words. A regex over the text for `gh` or `push` held a stub
    `gh` on PATH, a JS `.push(` and a plain push (2026-10-31). The blank-split words,
    ends trimmed, count too: a heredoc's body is text to the reader but commands to a
    shell fed it (`bash <<EOF`), and the reader fails on nesting too deep. Each word
    keeps whether it is computed: read as literal text, `eval $Z; npm $V` passed as no
    publish. A computed `eval` or shell `-c` body in the blank-split words adds a Body
    (_body).
    """
    try:
        read = shell_cmd.words(command)
    except Exception:  # noqa: BLE001 — the blank-split words alone
        read = []
    words = [*read, *map(_text_word, command.split())]
    return _word_runs(words, len(read)) + _body(words[len(read) :])


def _word_runs(words: Sequence[shell_cmd.Word], read: int) -> list[shell_cmd.Cmd]:
    """Return a loose command from each git, HOSTS, PUBLISHERS, ... word on.

    read, how many of words the reader read: the rest are another copy of them.
    """
    # a NAME=value word is read as its value (`X='gh pr close 5'`)
    names = [program_name(re.sub(r"^[A-Za-z_]\w*=", "", w.text)) for w in words]
    out: list[shell_cmd.Cmd] = []
    for i, name in enumerate(names):
        if name in ("git", *HOSTS, *PUBLISHERS, *RELEASERS, *HTTP_TOOLS):
            # only a git, gh or glab word ends one: a publisher's may be a value
            # (`gh -R npm pr merge`). A publisher's own words go on past a git word,
            # which may be the command it runs (`uv run git $X`)
            # A run ends where the reader's words do: the blank-split copy after them
            # repeats the command, words before this one too
            end = min(read if i < read else len(names), i + TEXT_WORDS + 1)
            ends = HOSTS if name in PUBLISHERS else ("git", *HOSTS)
            end = next((k for k in range(i + 1, end) if names[k] in ends), end)
            cmd = shell_cmd.Cmd([], [shell_cmd.literal(name), *words[i + 1 : end]])
            cmd.loose = True  # words in no known order: outward_kind reads them loosely
            out.append(cmd)
    return out


def _shell_body(words: Sequence[shell_cmd.Word], i: int) -> int | None:
    """Return the index of the `-c` string of the shell named by words[i], or None.

    Its options read as bash reads them (`sh -ec "$C"`).
    """
    if _basename(words[i].text) not in shell_cmd.SHELLS:
        return None
    j, shell_c = i + 1, False
    while j < len(words) and words[j].text[:1] in "-+" and words[j].text != "--":
        t = words[j].text
        shell_c |= not t.startswith("--") and "c" in t
        j += 2 if t in shell_cmd.SHELL_VALUED else 1
    j += j < len(words) and words[j].text == "--"
    return j if shell_c and j < len(words) else None


def _computed_at(words: Sequence[shell_cmd.Word], i: int) -> bool:
    """Return whether words[i] runs a computed body: `eval $Z`, `bash -c "$C"`.

    An `eval` whose next word is computed, or a shell's computed `-c` string.
    """
    if _basename(words[i].text) == "eval":
        return any(not w.static for w in words[i + 1 : i + 2])
    j = _shell_body(words, i)
    return j is not None and not words[j].static


def _body(blank: Sequence[shell_cmd.Word]) -> list[shell_cmd.Cmd]:
    """Return a Body for the first computed `eval` or `-c` body in blank-split words.

    Text the reader cannot follow has no command positions: a heredoc's body fed to a
    shell, a command nested too deep for the reader; there a false match only asks.
    """
    for i in range(len(blank)):
        if _computed_at(blank, i):
            return [Body([], list(blank[i : i + TEXT_WORDS + 1]))]
    return []


def _text_word(token: str) -> shell_cmd.Word:
    """Return a blank-split token, its ends trimmed, as a word: computed if it expands.

    A `$` or backtick anywhere in the token marks it, its own `$V` trimmed to `V` too.
    """
    w = shell_cmd.Word()
    w.add(
        "exp" if re.search(r"[$`]", token) else "q",
        re.sub(r"^[$(`'\"]+|[)`'\";&|]+$", "", token),
    )
    return w


def _ff_only(args: Sequence[shell_cmd.Word]) -> bool:
    """Return whether the last of --ff, --no-ff and --ff-only in args is --ff-only."""
    modes = [a.text for a in args if a.text in ("--ff", "--no-ff", "--ff-only")]
    return modes[-1:] == ["--ff-only"]


def makes_commit(command: str, cwd: str | None = None) -> bool:
    """Return whether the command makes a commit of its own.

    A fast-forward-only merge makes none (the last of --ff, --no-ff and --ff-only is the
    one git uses).
    """
    cmds = bash_commands(command, cwd)
    if cmds is None:
        cmds = text_commands(command)
    return any(
        (g := shell_cmd.git_args(c))
        and g[1] in COMMITTING
        and not (g[1] == "merge" and _ff_only(g[2]))
        for c in cmds
    )


def _config_writes(args: Sequence[shell_cmd.Word]) -> bool:
    """Return whether `git config` with these arguments writes.

    A read is a read action (CONFIG_READS, or the `get` and `list` subcommands) or
    exactly one key and no value, either beside the modifiers that only shape a read
    (CONFIG_MODIFIERS, CONFIG_VALUED). Every other `git config` with arguments writes:
    a hunter's hooks-path change once passed every hold (F109).
    """
    rest: list[str] = []
    words = iter(args)
    for w in words:
        if w.text in CONFIG_VALUED:
            _ = next(words, None)
        elif w.text not in CONFIG_MODIFIERS and w.text.partition("=")[0] not in (
            CONFIG_VALUED  # `--file=<f>`
        ):
            rest.append(w.text)
    if not args or rest[:1] in (["get"], ["list"]):
        return False
    if rest[:1] and rest[0] in CONFIG_WRITE_SUBCOMMANDS:
        return True
    if flags := [t for t in rest if t.startswith("-")]:
        return not set(flags) <= CONFIG_READS
    return len(rest) != 1


def _inline_alias(opts: shell_cmd.GitOptions) -> bool:
    """Return whether git's options set an alias or include config (CONFIG_INDIRECT).

    The alias hides the subcommand it runs: `git -c alias.sv=commit sv` commits while
    makes_commit reads `sv`; `-c include.path=<file>` may define one.
    """
    for opt, value in opts:
        if opt in ("-c", "--config-env") and value is not None:
            key = value.text
        elif opt.startswith("--config-env="):
            key = opt.removeprefix("--config-env=")
        else:
            continue
        if key.lower().startswith(CONFIG_INDIRECT):
            return True
    return False


def _git_commands(command: str, cwd: str | None) -> list[shell_cmd.Cmd]:
    """Return the commands makes_commit reads: bash_commands, else text_commands."""
    cmds = bash_commands(command, cwd)
    return text_commands(command) if cmds is None else cmds


def writes_git_config(command: str, cwd: str | None = None) -> bool:
    """Return whether the command writes git's config or runs git with an inline alias.

    Read as makes_commit reads it; any other `-c k=v` is judged by its subcommand. A
    git command beside a GIT_CONFIG_* assignment (CONFIG_VARS) counts as an inline
    alias: read in the text, so `export` and `env` set it alike.
    """
    found = False
    for c in _git_commands(command, cwd):
        if (g := shell_cmd.git_args(c)) is None:
            continue
        found = True
        opts, sub, args = g
        if _inline_alias(opts) or (sub == "config" and _config_writes(args)):
            return True
    return found and bool(CONFIG_VARS.search(command))
