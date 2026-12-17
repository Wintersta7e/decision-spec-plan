# SPDX-License-Identifier: MIT
"""Outward actions on the hosted repository or a registry, and review comments.

While a route is active each Bash line is local, outward or unknown (F81). The lead
asks the user before an outward action and a route agent never runs one; a line with
only local and unknown parts runs, and a check that raises passes the call (hook.py);
a push is the pre-push hook's. A review comment or note posted to GitHub or GitLab
is held while the review's decision document fails its check (F104).

Outward (outward_kind):
- O1 a `gh`/`glab` subcommand off its read-only list (FORGE_READS);
- O2 a package, image or release publish;
- O3 a remote ref delete by `git push`;
- O4 an HTTP write to a host that is not loopback.
Unknown (commands.Unknown; the reason each gives is REASONS'):
- K1 a script it cannot open now, or one nested deeper than it follows;
- K2 a shell fed another program's output;
- K3 a computed command name or body;
- K4 a runner option it does not know;
- K5 a task-runner entry it cannot read;
- K6 a script this command writes before it runs it;
- K7 an interpreter body or program file that may start a process;
- K8 a command line it fails to parse.
Stated limits (references/gates.md), read as local; it reads files, never runs one:
- deploy tools (`vercel`, `firebase deploy`, `terraform apply`, `kubectl apply`, ...);
- a publish by a tool off its publisher list (commands.PUBLISHERS, RELEASERS);
- a program a package runner runs by its literal name (`npx`, `npm exec`, `pnpm dlx`,
  `yarn dlx`, `bunx`, `uvx`, `pipx run`): its own code, as any installed tool's (a
  publisher run so is read);
- a tool's own plugin and config loading where the reader does not model the tool
  (`pytest -p mod`, `conftest.py`, a config file the tool finds by itself);
- task runners other than `make` and the npm family;
- a computed name inside a non-shell file (`"pu"+"sh"`);
- a verb, noun or method only a computed word gives, one the line's own assignments do
  not fill (`npm $V`, `gh $X`, `curl -X $M`, a command substitution, a `read`); a
  static one (bare, `export`, `declare`, `local`, `readonly`, `typeset`, an array, a
  `for` list) is read as each value it may take: every static value the line gives
  it, a later `export V` or `readonly V` keeping them, a computed assignment or a
  `source` adding none and removing none (`V=publish; V=$(cat x); npm $V` holds), and
  a name the line also sets to a value it cannot name, or `source`s past, is read
  unfilled too, held if any reading is outward
  (`X=--version; X=$(cat y); gh $X pr merge 1` holds); an attribute of `declare`,
  `local` or `typeset` only adds readings: `-l` or `-u` each later static value
  cased, character by character, beside it (`declare -u V; V=publish; npm $V`
  holds), `-i`, `-n` or `-A` the value unread; a name with no static value, and an
  associative array's keyed element (`${M[k]}`), stay unread;
- a process an interpreter's program file starts: its text is never read as commands
  (a docstring or comment naming one runs), a pwsh script's alone (`pwsh -File x.ps1`,
  or `./x.ps1` by its `#!`);
- a file written by a program other than those listed (`sed -i`, `base64 -d >`);
- a container's or remote host's own files;
- config a tool finds itself: a repo's or the user's git config, `~/.ssh/config`,
  `.npmrc`, `.yarnrc`, `.yarnrc.yml`, `bunfig.toml`, rg's and ack's config files,
  `.curlrc`, `.wgetrc` and httpie's config;
- dependencies' own install scripts in `node_modules`, and `npm pack`'s prepack,
  prepare and postpack scripts;
- interpreter module resolution past the options and variables read (site-packages,
  `.pth`, `node_modules`, gems);
- curl, wget and httpie options are curl 8.5's, wget 1.21's and a fixed httpie list: a
  newer option, long or short, is unread (a write beside it is still read).
"""

import bisect
import functools
import os
import pathlib
import re
import types
import urllib.parse
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Literal, NamedTuple

import shell_cmd

if TYPE_CHECKING:
    from . import grants

from . import common
from .commands import (
    DATA_ONLY,
    HTTP_TOOLS,
    PIPE_FILTERS,
    PROGRAM_OPTIONS,
    PROXY_VARS,
    PUBLISHERS,
    RELEASERS,
    Body,
    Reading,
    bash_commands,
    program_name,
    read_line,
    text_commands,
)
from .common import as_dict

# The subcommands of each forge CLI that change nothing on the host: each noun and the
# verbs it reads with, `*` any verb, `` none. Any other subcommand, an alias or an
# extension included, is an outward action on the hosted repository: the lead asks the
# user each time and a route agent never runs one (F81). A deny-list of writes missed
# `gh pr create` and `gh issue create`. Each member has a test row.
FORGE_READS: Mapping[str, Mapping[str, frozenset[str]]] = types.MappingProxyType(
    {
        "gh": types.MappingProxyType(
            {
                "run": frozenset({"watch", "view", "list", "download"}),
                "pr": frozenset(
                    {"view", "list", "diff", "checks", "status", "checkout"}
                ),
                "issue": frozenset({"view", "list", "status"}),
                "repo": frozenset({"view", "clone"}),
                "release": frozenset({"view", "list", "download"}),
                "workflow": frozenset({"view", "list"}),
                "auth": frozenset({"status", "token"}),
                "search": frozenset({"*", ""}),
                "help": frozenset({"*", ""}),
                "browse": frozenset(),
            }
        ),
        "glab": types.MappingProxyType(
            {
                "mr": frozenset({"view", "list", "diff", "checkout"}),
                "issue": frozenset({"view", "list"}),
                "ci": frozenset({"view", "list", "status", "trace", "lint"}),
                "release": frozenset({"view", "list", "download"}),
                "repo": frozenset({"view", "clone"}),
                "auth": frozenset({"status", "token"}),
                "config": frozenset({"get"}),
                "help": frozenset({"*", ""}),
            }
        ),
    }
)


def _options(**roles: str) -> dict[str, str]:
    """Return an option table: each blank-separated option of a role mapped to it."""
    return {o: role for role, names in roles.items() for o in names.split()}


# Each HTTP client's options (_http_parts): `write` sends its value as a body, `body`
# (no value) sends one, `method` names the method, `far` may send the request past the
# hosts named, `follow` (no value) follows a redirect, which may lead past them (wget
# follows one unless its `redirects` value is 0), `config` reads options from its
# value (both), `url` names a host, `value` takes a value that is none of these,
# `flag` takes none. An option missing here may do any of these (_long_role, _option).
# curl's are its 8.5 `--help all`, wget's its 1.21 `--help` (its `-n` takes the
# letters after it: `-nv`, `-nc`, `-np`).
HTTP_OPTIONS = types.MappingProxyType(
    {
        "curl": _options(
            write="-d --data --data-raw --data-binary --data-urlencode --data-ascii "
            "--json -F --form --form-string -T --upload-file -Q --quote",
            method="-X --request",
            far="-x --proxy --preproxy --proxy1.0 --resolve --connect-to --socks4 "
            "--socks4a --socks5 --socks5-hostname",
            follow="-L --location --location-trusted",
            config="-K --config",
            url="--url",
            value="--abstract-unix-socket --alt-svc --aws-sigv4 --cacert --capath -E "
            "--cert --cert-type --ciphers --connect-timeout -C --continue-at -b "
            "--cookie -c --cookie-jar --create-file-mode --crlfile --curves "
            "--delegation --dns-interface --dns-ipv4-addr --dns-ipv6-addr "
            "--dns-servers --doh-url -D --dump-header --egd-file --engine "
            "--etag-compare --etag-save --expect100-timeout --ftp-account "
            "--ftp-alternative-to-user --ftp-method -P --ftp-port "
            "--ftp-ssl-ccc-mode --happy-eyeballs-timeout-ms --haproxy-clientip "
            "-H --header -h --help --hostpubmd5 --hostpubsha256 --hsts "
            "--interface --ipfs-gateway --keepalive-time --key --key-type --krb "
            "--libcurl --limit-rate --local-port --login-options --mail-auth "
            "--mail-from --mail-rcpt --max-filesize --max-redirs -m --max-time "
            "--netrc-file --noproxy --oauth2-bearer -o --output --output-dir "
            "--parallel-max --pass --pinnedpubkey --proto --proto-default "
            "--proto-redir --proxy-cacert --proxy-capath --proxy-cert "
            "--proxy-cert-type --proxy-ciphers --proxy-crlfile --proxy-header "
            "--proxy-key --proxy-key-type --proxy-pass --proxy-pinnedpubkey "
            "--proxy-service-name --proxy-tls13-ciphers --proxy-tlsauthtype "
            "--proxy-tlspassword --proxy-tlsuser -U --proxy-user --pubkey "
            "--random-file -r --range --rate -e --referer --request-target "
            "--retry --retry-delay --retry-max-time --sasl-authzid "
            "--service-name --socks5-gssapi-service -Y --speed-limit -y "
            "--speed-time --stderr -t --telnet-option --tftp-blksize -z "
            "--time-cond --tls-max --tls13-ciphers --tlsauthtype --tlspassword "
            "--tlsuser --trace --trace-ascii --trace-config --unix-socket "
            "--url-query -u --user -A --user-agent --variable -w --write-out",
            flag="--anyauth -a --append --basic --ca-native --cert-status "
            "--compressed --compressed-ssh --create-dirs --crlf --digest -q "
            "--disable --disable-eprt --disable-epsv --disallow-username-in-url "
            "--doh-cert-status --doh-insecure -f --fail --fail-early "
            "--fail-with-body --false-start --form-escape --ftp-create-dirs "
            "--ftp-pasv --ftp-pret --ftp-skip-pasv-ip --ftp-ssl-ccc "
            "--ftp-ssl-control -G --get -g --globoff --haproxy-protocol -I "
            "--head --http0.9 -0 --http1.0 --http1.1 --http2 "
            "--http2-prior-knowledge --http3 --http3-only "
            "--ignore-content-length -i --include -k --insecure -4 --ipv4 -6 "
            "--ipv6 -j --junk-session-cookies -l --list-only "
            "--mail-rcpt-allowfails -M --manual --metalink "
            "--negotiate -n --netrc --netrc-optional -: --next --no-alpn -N "
            "--no-buffer --no-clobber --no-keepalive --no-npn "
            "--no-progress-meter --no-sessionid --ntlm --ntlm-wb -Z --parallel "
            "--parallel-immediate --path-as-is --post301 --post302 --post303 -# "
            "--progress-bar --proxy-anyauth --proxy-basic --proxy-ca-native "
            "--proxy-digest --proxy-http2 --proxy-insecure --proxy-negotiate "
            "--proxy-ntlm --proxy-ssl-allow-beast --proxy-ssl-auto-client-cert "
            "--proxy-tlsv1 -p --proxytunnel --raw -J --remote-header-name -O "
            "--remote-name --remote-name-all -R --remote-time --remove-on-error "
            "--retry-all-errors --retry-connrefused --sasl-ir -S --show-error -s "
            "--silent --socks5-basic --socks5-gssapi --socks5-gssapi-nec --ssl "
            "--ssl-allow-beast --ssl-auto-client-cert --ssl-no-revoke --ssl-reqd "
            "--ssl-revoke-best-effort -2 --sslv2 -3 --sslv3 --styled-output "
            "--suppress-connect-headers --tcp-fastopen --tcp-nodelay "
            "--tftp-no-options -1 --tlsv1 --tlsv1.0 --tlsv1.1 --tlsv1.2 "
            "--tlsv1.3 --tr-encoding --trace-ids --trace-time -B --use-ascii -v "
            "--verbose -V --version --xattr",
        ),
        "wget": _options(
            write="--post-data --post-file --body-data --body-file",
            method="--method",
            far="-i --input-file -B --base",
            redirects="--max-redirect",
            config="-e --execute --config",
            value="-n -o --output-file -a --append-output --report-speed "
            "--rejected-log -t --tries --retry-on-http-error -O --output-document "
            "--start-pos --progress -T --timeout --dns-timeout --connect-timeout "
            "--read-timeout -w --wait --waitretry -Q --quota --bind-address "
            "--limit-rate --restrict-file-names --prefer-family --user "
            "--password --use-askpass --local-encoding --remote-encoding -P "
            "--directory-prefix --cut-dirs --http-user --http-password "
            "--default-page --header --compression --proxy-user "
            "--proxy-password --referer -U --user-agent --load-cookies "
            "--save-cookies --secure-protocol --certificate --certificate-type "
            "--private-key --private-key-type --ca-certificate --ca-directory "
            "--crl-file --pinnedpubkey --random-file --ciphers --hsts-file "
            "--ftp-user --ftp-password --warc-file --warc-header "
            "--warc-max-size --warc-dedup --warc-tempdir -l --level --backups "
            "-A --accept -R --reject --accept-regex --reject-regex --regex-type "
            "-D --domains --exclude-domains --follow-tags --ignore-tags -I "
            "--include-directories -X --exclude-directories",
            flag="-V --version -h --help -b --background -d --debug -q --quiet -v "
            "--verbose --no-verbose -F --force-html --no-config "
            "--retry-connrefused --retry-on-host-error --no-clobber --no-netrc "
            "-c --continue --show-progress -N --timestamping "
            "--no-if-modified-since --no-use-server-timestamps -S "
            "--server-response --spider --random-wait --no-proxy --no-dns-cache "
            "--ignore-case -4 --inet4-only -6 --inet6-only --ask-password "
            "--no-iri --unlink --xattr --no-directories -x --force-directories "
            "--no-host-directories --protocol-directories --no-cache -E "
            "--adjust-extension --ignore-length --save-headers "
            "--no-http-keep-alive --no-cookies --keep-session-cookies "
            "--content-disposition --content-on-error --auth-no-challenge "
            "--https-only --no-check-certificate --no-hsts --no-remove-listing "
            "--no-glob --no-passive-ftp --preserve-permissions --retr-symlinks "
            "--ftps-implicit --ftps-resume-ssl --ftps-clear-data-connection "
            "--ftps-fallback-to-ftp --warc-cdx --no-warc-compression "
            "--no-warc-digests --no-warc-keep-log -r --recursive --delete-after "
            "-k --convert-links --convert-file-only -K --backup-converted -m "
            "--mirror -p --page-requisites --strict-comments --follow-ftp -H "
            "--span-hosts -L --relative --trust-server-names --no-parent",
        ),
        # httpie (`http`, `https`, `httpie`) and xh (`xh`, `xhs`)
        "http": _options(
            write="--raw",
            body="-f --form --multipart",
            far="--proxy --resolve",
            follow="-F --follow",
            value="-a --auth -A --auth-type -o --output --session --session-read-only "
            "--verify --cert --cert-key --cert-key-pass --timeout --max-redirects "
            "--max-headers -p --print -P --history-print --pretty -s --style "
            "--boundary --default-scheme --response-charset --response-mime "
            "--format-options --ssl --ciphers --bearer --http-version --interface "
            "--unix-socket",
            flag="-j --json -x --compress --unsorted --sorted -h --headers -m --meta "
            "-b --body -v --verbose --all -S --stream -d --download -c --continue -q "
            "--quiet --ignore-netrc --offline --check-status --path-as-is "
            "--chunked -I --ignore-stdin --help --manual --version --traceback "
            "--debug --https --native-tls --curl --curl-long",
        ),
    }
)
# How much of an action and of its command a hold quotes.
EXCERPT = 120
# Why each class of part the check cannot read (commands.Unknown) may act outward: the
# reason line_state gives.
REASONS = {
    "K1": "a script it cannot open now",
    "K1-deep": "a script nested deeper than it follows",
    "K2": "a shell fed another program's output",
    "K3": "a computed command name or body",
    "K4": "a runner option it does not know",
    "K5": "a task-runner entry it cannot read",
    "K6": "a script this command writes before it runs it",
    "K7": "an interpreter body or program file that may start a process",
    "K8": "a command line it fails to parse",
}
# The commands that post a review comment or note: each tool's noun and verbs, and the
# REST paths a POST to which posts one (F104).
REVIEW_VERBS = {
    "gh": ("pr", {"review", "comment"}),
    "glab": ("mr", {"note", "comment"}),
}
REVIEW_PATHS = {
    "gh": re.compile(r"\b(?:issues|pulls)/[^/\s]+/(?:comments|reviews)\b"),
    "glab": re.compile(r"/(?:notes|discussions)\b"),
}
# the GraphQL mutations that post a pull request comment or review
REVIEW_MUTATION = re.compile(
    r"\b(?:addComment|addPullRequestReview\w*|submitPullRequestReview)\b"
)
# The subset that posts a review itself, held even where no index records one (F104).
REVIEW_SHAPES = {"gh": ("pr", {"review"})}
REVIEW_SHAPE_PATHS = {"gh": re.compile(r"\bpulls/[^/\s]+/reviews\b")}
REVIEW_SHAPE_MUTATION = re.compile(
    r"\b(?:addPullRequestReview\w*|submitPullRequestReview)\b"
)


_PR_VERBS = {
    "mr-create": ("create",),
    "mr-edit": ("edit", "ready"),
    "mr-comment": (
        "comment",
        "review",
    ),  # `review --approve`: mr-approve (_forge_action)
    "mr-merge": ("merge",),
    "mr-close": ("close",),
}
_MR_VERBS = {
    "mr-create": ("create",),
    "mr-edit": ("update",),
    "mr-comment": ("note",),
    "mr-approve": ("approve",),
    "mr-merge": ("merge",),
    "mr-close": ("close",),
}
# a reopen undoes a close: no close grant covers it (no grant verb names it yet)
_ISSUE_VERBS = {"issue-create": ("create",), "issue-close": ("close",)}
_GH_ISSUE = {**_ISSUE_VERBS, "issue-edit": ("edit",), "issue-comment": ("comment",)}
_GLAB_ISSUE = {**_ISSUE_VERBS, "issue-edit": ("update",), "issue-comment": ("note",)}
# The forge subcommands a held part names as a grant's verb (grants.VERBS): (tool, noun,
# verb) to that verb. Any other subcommand names none: the user is asked each time.
FORGE_VERBS: Mapping[tuple[str, str, str], str] = types.MappingProxyType(
    {
        **{("gh", "pr", w): v for v, ws in _PR_VERBS.items() for w in ws},
        **{("glab", "mr", w): v for v, ws in _MR_VERBS.items() for w in ws},
        **{("gh", "issue", w): v for v, ws in _GH_ISSUE.items() for w in ws},
        **{("glab", "issue", w): v for v, ws in _GLAB_ISSUE.items() for w in ws},
        ("gh", "workflow", "run"): "ci-run",
        ("gh", "run", "rerun"): "ci-run",
        **{("glab", "ci", w): "ci-run" for w in ("run", "retry", "trigger")},
        **{("gh", "release", w): "release" for w in ("create", "upload", "edit")},
        **{("glab", "release", w): "release" for w in ("create", "upload")},
    }
)
_COMMENT = ("-b --body -F --body-file", "-w --web --yes --create-if-none")
_GH_EDIT = (
    "-b --body -F --body-file -t --title -m --milestone --add-assignee"
    " --remove-assignee --add-label --remove-label --add-project --remove-project"
)
_GLAB_EDIT = (
    "-t --title -d --description -l --label -u --unlabel -a --assignee -m --milestone"
)
# The options a request or issue verb reads (_accounted), as its CLI documents them:
# (tool, noun, verb) to those that take a value, then those that take none; `-R` and
# `--repo` take one for each. Any other is asked: it may take the next word for its
# value, or do what no grant names (`-e`/`--editor`, `--edit-last`: an earlier comment).
FORGE_OPTIONS: Mapping[tuple[str, str, str], tuple[str, str]] = types.MappingProxyType(
    {
        ("gh", "pr", "close"): ("-c --comment", "-d --delete-branch"),
        ("gh", "pr", "comment"): _COMMENT,
        ("gh", "pr", "edit"): (
            f"{_GH_EDIT} -B --base --add-reviewer --remove-reviewer",
            "--remove-milestone",
        ),
        ("gh", "pr", "ready"): ("", "--undo"),
        ("gh", "pr", "review"): (
            "-b --body -F --body-file",
            "-a --approve -c --comment -r --request-changes",
        ),
        ("gh", "pr", "merge"): (
            (
                "-A --author-email -b --body -F --body-file -t --subject"
                " --match-head-commit"
            ),
            (
                "--admin --auto -d --delete-branch --disable-auto -m --merge -r"
                " --rebase -s --squash"
            ),
        ),
        ("gh", "issue", "close"): ("-c --comment -r --reason --duplicate-of", ""),
        ("gh", "issue", "edit"): (_GH_EDIT, "--remove-milestone"),
        ("gh", "issue", "comment"): _COMMENT,
        ("glab", "mr", "merge"): (
            "-m --message --sha --squash-message",
            (
                "--auto-merge -d --remove-source-branch -r --rebase -s --squash -y"
                " --yes --when-pipeline-succeeds"
            ),
        ),
        ("glab", "mr", "note"): ("-m --message", "--unique"),
        ("glab", "mr", "approve"): ("-s --sha", ""),
        ("glab", "mr", "update"): (
            f"{_GLAB_EDIT} -r --reviewer --target-branch",
            "--draft --ready --unassign -y --yes",
        ),
        ("glab", "issue", "update"): (
            _GLAB_EDIT,
            "-c --confidential -p --public --unassign",
        ),
        ("glab", "issue", "note"): ("-m --message", "--unique"),
    }
)
# The options that name an action's ref, by tool and verb; glab's `ci run` names its
# branch with `--branch`
REF_OPTIONS = {
    ("gh", "mr-create"): ("--head", "-H"),
    ("glab", "mr-create"): ("--source-branch", "-s"),
    ("gh", "ci-run"): ("--ref", "-r"),
    ("glab", "ci-run"): ("--ref", "-r", "--branch", "-b"),
}
# The options that hand a CI run inputs or variables, by tool: `gh workflow run`'s and
# `glab ci run`'s documented ones. A run given them does more than a grant named.
CI_INPUTS = {
    "gh": ("-f", "-F", "--field", "--raw-field", "--json"),
    "glab": (
        "-i",
        "--input",
        "-f",
        "--variables",
        "--variables-env",
        "--variables-file",
        "--variables-from",
    ),
}
COMPUTED = re.compile(r"[$`]")
# the assignments a line may lead with and still name its action: the forge CLIs' host
# and repository, which the action reads; any other (HOME, GITLAB_CONFIG_DIR) may change
# what git or the CLI reads past what the hook's own environment resolves
LONE_ASSIGNS = frozenset({"GH_HOST", "GH_REPO", "GITLAB_HOST", "GITLAB_URI"})
ASSIGN = re.compile(r"([A-Za-z_]\w*)(?:\[[^]]*\])?\+?=")
# the `git push` options a delete's action may carry: none pushes another ref
PUSH_OPTIONS = frozenset(
    {
        "--delete",
        "--force",
        "--force-with-lease",
        "--dry-run",
        "--no-verify",
        "--atomic",
    }
)


def publish_word(tool: str, w: shell_cmd.Word) -> bool:
    """Return whether word w of a PUBLISHERS command publishes.

    It does as its verb, a push flag or output (`--push=true`, `-o type=registry`), or
    a gradle task that may abbreviate `publish…` (`pTML`). A computed word the line's
    own assignments do not fill (`npm $V`) is no verb: an action resting on it alone is
    not visibly outward, so the line runs.
    """
    t = w.text
    if t in PUBLISHERS[tool] or t.startswith("--push"):
        return True
    if re.search(r"(?i)\b(?:type=registry|push=(?:1|t|true))\b", t):
        return True
    # gradle runs a task by any camel or kebab abbreviation (`pTML`, `PTML`, `p-t-m-l`):
    # a task word that opens with p may be one
    return tool in ("gradle", "gradlew") and bool(
        re.match(r"(?i)p", t.rpartition(":")[2])
    )


def _api_call(rest: Sequence[str]) -> tuple[str | None, list[str]]:
    """Return an `api` command's method option, None without one, and its fields."""
    after = [*rest[rest.index("api") + 1 :], ""]
    method: str | None = None
    fields: list[str] = []
    for i, w in enumerate(after[:-1]):
        if m := re.fullmatch(r"(?:-X|--method)=?(.*)", w):
            method = (m[1] or after[i + 1]).upper()
        elif re.match(r"-[fF]|--(?:field|raw-field|input)\b", w):
            fields.append(w + " " + after[i + 1])
    return method, fields


# The `api` options of gh and glab that take a value (the next word, without `=`),
# and those that take none
API_VALUE = frozenset(
    [
        "-X",
        "--method",
        "-H",
        "--header",
        "-f",
        "--raw-field",
        "-F",
        "--field",
        "--input",
        "-q",
        "--jq",
        "-t",
        "--template",
        "-p",
        "--preview",
        "--cache",
        "--hostname",
        "-R",
        "--repo",
    ]
)
API_FLAGS = frozenset(
    ["-i", "--include", "--paginate", "--silent", "--slurp", "--verbose"]
)


def _api_endpoint(rest: Sequence[str]) -> str | None:
    """Return an `api` call's endpoint: its first word that is no option or its value.

    None after an option off API_VALUE and API_FLAGS (an attached short form like
    `-XPOST` included): it may take the next word as its value.
    """
    after = iter(rest[rest.index("api") + 1 :])
    for w in after:
        if not w.startswith("-"):
            return w
        name, eq, _ = w.partition("=")
        if name in API_VALUE:
            if not eq:
                _ = next(after, None)
        elif w not in API_FLAGS:
            return None
    return None


def _gh_api(tool: str, rest: Sequence[str], verb: Sequence[str]) -> bool:
    """Return whether a `gh api` or `glab api` call writes.

    A method other than GET or HEAD writes (`-X FOO`), else a field (which makes it a
    POST), but a graphql query only when it is a mutation or read from a file. A
    computed method (`-X $M`) or query (`query="$Q"`) shows no write: the call runs.
    gh's `markdown` and glab's `ci/lint` render or check the text sent, whatever the
    method: a read, when the endpoint is read past every option (_api_endpoint).
    """
    endpoint = _api_endpoint(rest) or ""
    if (tool == "gh" and endpoint in ("markdown", "/markdown")) or (
        tool == "glab"
        and re.fullmatch(r"/?(?:projects/[^/\s$`?#]+/)?ci/lint", endpoint)
    ):
        return False
    method, fields = _api_call(rest)
    if method:
        return not re.search(r"[$`]", method) and method not in ("GET", "HEAD")
    if verb[1:2] == ["graphql"]:
        return any(re.search(r"\bmutation\b|=@|^--input", f) for f in fields)
    return bool(fields)


def _positional(rest: Sequence[str]) -> list[str]:
    """Return the words that are no option or its value: the noun and verb first.

    (`gh -R o/r pr merge`, `gh pr -R o/r close`, `gh api --hostname h graphql`); a
    later word is a value (`--label delete`).
    """
    verb: list[str] = []
    skip = False
    for w in rest:
        if not (skip or w.startswith("-")):
            verb.append(w)
        skip = w in ("-R", "--repo", "--hostname")
    return verb


def _help(rest: Sequence[str]) -> bool:
    """Return whether a forge command's words ask for its help or version only.

    A `--help`, `-h` or `--version` before any `--`, unless the word before it is an
    option that may take it as its value (`--title --help`).
    """
    for i, w in enumerate(rest):
        if w == "--":
            return False
        before = rest[i - 1] if i else ""
        if w in ("--help", "-h", "--version") and not (
            before.startswith("-") and "=" not in before
        ):
            return True
    return False


def _opted(rest: Sequence[str]) -> bool:
    """Return whether an option but `-R`/`--repo` and its value comes before the verb.

    The CLI's own parser may take the next word as that option's value (`gh pr
    --subject view merge` merges), so the first two positional words are not its noun
    and verb.
    """
    skip = noun = False
    for w in rest:
        if skip:
            skip = False
        elif w in ("-R", "--repo"):
            skip = True
        elif w.startswith("-"):
            if not (w.startswith("--repo=") or re.fullmatch(r"-R[^-].*", w)):
                return True
        elif noun:
            return False
        else:
            noun = True
    return False


def _forge_writes(tool: str, rest: Sequence[str], *, loose: bool = False) -> bool:
    """Return whether a `gh` or `glab` command's words may act on the hosted repository.

    Each does unless its first two positional words are a pair of FORGE_READS (a noun
    that reads with every verb or with none too) with no option before the verb but
    the repository's (_opted), or it calls `api` with no write (_gh_api). Words read
    from text the reader could not follow (loose) are in no known order: a
    subcommand-shaped word anywhere after the noun that is not one of its reads may be
    the verb. Only a built-in noun (one of FORGE_READS) reads with a help flag or
    `browse -n`: an alias or extension may run anything it is given. A computed word
    the line does not fill names nothing: the noun is the first static positional word
    (`gh $X pr merge 1` merges), and after a computed verb only a later static word
    off its reads may be the verb (`gh pr $V 5` and `gh $X` run).
    """
    verb = _positional(rest)
    if "--delete-branch" in rest:
        return True
    while verb and re.search(r"[$`]", verb[0]):
        verb = verb[1:]
    if not verb:
        return False
    if verb[0] == "api":
        return _gh_api(tool, rest, verb)
    reads = FORGE_READS[tool].get(verb[0])
    if reads is None:
        return True
    second = verb[1] if len(verb) > 1 else ""
    computed = bool(re.search(r"[$`]", second))
    after = verb[2:] if computed else rest[rest.index(verb[0]) + 1 :]
    unlisted = (loose or computed) and any(
        "*" not in reads and w not in reads
        for w in after
        if re.fullmatch(r"[A-Za-z][\w-]*", w)
    )
    if not unlisted and (
        _help(rest)
        or (verb[0] == "browse" and any(w in ("-n", "--no-browser") for w in rest))
    ):
        return False
    return unlisted or _opted(rest) or not (computed or "*" in reads or second in reads)


def _loopback(url: tuple[str, bool]) -> bool:
    """Return whether a URL word names this machine (common.near_url): no far host.

    Loopback (localhost, 127.0.0.0/8, ::1, httpie's `:8080/x`), a `file:` URL with no
    far host, `-`, and under WSL its default-route gateway (common.wsl_gateway); a
    bare host word curl reads as a host (`path`) is not. url is the word's text and
    whether it is static: a computed word names the host of its literal head
    (`http://127.0.0.1:1/$x`: a scheme, a host, a port, then `/`), any host without one.
    """
    text, static = url
    if not static:
        head = re.match(
            r"[A-Za-z][\w+.-]*://(\[[0-9A-Fa-f:.]*\]|[\w.-]+)(?::\d+)?/", text
        )
        return head is not None and _loopback((head[0], True))
    kind = common.near_url(text)
    if kind is None:  # only a host no other rule makes near asks for the gateway
        kind = common.near_url(text, gateway=common.wsl_gateway())
    return kind not in (None, "path")


@functools.cache
def _long_names(tool: str) -> Mapping[str, str]:
    """Return the long options of tool's HTTP_OPTIONS with their `--no-` forms.

    A flag's or a `follow` option's `--no-X` is a flag, and so is the `--X` of a
    `--no-X` flag; httpie resets any option by its `--no-` form.
    """
    names = {o: r for o, r in HTTP_OPTIONS[tool].items() if o.startswith("--")}
    turned: dict[str, str] = {}
    for o, r in names.items():
        if r in ("flag", "follow") or tool == "http":
            turned["--no-" + o[2:]] = "flag"
        if r == "flag" and o.startswith("--no-"):
            turned["--" + o[5:]] = "flag"
    return types.MappingProxyType({**turned, **names})


def _long_role(tool: str, name: str) -> str:
    """Return the role of a long option name of tool, `unknown` off its table.

    wget and httpie take a unique prefix of a name as that option (getopt_long,
    argparse), an ambiguous one is unknown; curl takes whole names only, and reads
    `--expand-<opt>` as `<opt>`.
    """
    names = _long_names(tool)
    if tool == "curl":
        return names.get(re.sub(r"^--expand-", "--", name), "unknown")
    if name in names:
        return names[name]
    hits = [r for o, r in names.items() if o.startswith(name)]
    return hits[0] if len(hits) == 1 else "unknown"


# The HTTP_OPTIONS roles whose options take no value.
NO_VALUE = frozenset({"body", "flag", "follow"})


def _option(tool: str, t: str) -> tuple[str | None, str | None, set[str]]:
    """Return an option word's role that takes a value, its value in the word, and set.

    The role is None for a flag, `unknown` for an option off tool's table (_long_role
    for a long one); the value None when it is the next word; set, the roles of the
    options in the word that take none (NO_VALUE: `body`, `follow`). A short cluster
    is read as flags up to the first option that takes a value, the rest of the word
    its value: the short options are each tool's whole list, so one off it may be one
    a newer version added.
    """
    if t.startswith("--"):
        name, eq, attached = t.partition("=")
        role = _long_role(tool, name)
        if role in NO_VALUE:
            return None, None, {role}
        return role, attached if eq else None, set()
    found: set[str] = set()
    for k in range(1, len(t)):
        role = HTTP_OPTIONS[tool].get(f"-{t[k]}", "unknown")
        if role not in NO_VALUE:
            return role, t[k + 1 :] or None, found
        found.add(role)
    return None, None, found


def _http_parts(
    tool: str, words: Sequence[shell_cmd.Word]
) -> tuple[bool, bool, list[tuple[str, bool]], str]:
    """Return an HTTP client's words read by its options (HTTP_OPTIONS[tool]).

    Whether they send a write (a body, or a static method other than GET or HEAD: a
    computed one shows none), whether
    the request may go past the hosts they name (a proxy, a name resolved elsewhere, a
    file of options or URLs, a redirect it may follow), and each word that may name a
    host, with whether it is static. Option clusters and `--opt=value` are read as
    their parts; an option the table does not know is unread, never a write. Last, why
    it may go past them, as a hold names it: the first far option word's name (never
    its value), else the redirect it may follow; empty when it may not.
    """
    write = far = False
    follows = tool == "wget"
    far_cause, follow_cause = "", "a redirect it may follow (wget's default)"
    targets: list[tuple[str, bool]] = []
    i = 0
    while i < len(words):
        w, i = words[i], i + 1
        t = w.text
        if t == "--":
            targets += [(x.text, x.static) for x in words[i:]]
            break
        if not t.startswith("-") or t == "-":
            targets.append((t, w.static))
            continue
        role, value, found = _option(tool, t)
        # the option's own name: a long one's before `=`, a cluster's up to its value
        name = (
            t.partition("=")[0]
            if t.startswith("--")
            else t[: len(t) - len(value or "")]
        )
        followed = f"a redirect it may follow (`{name}`)"
        write |= "body" in found
        follow_cause = followed if "follow" in found and not follows else follow_cause
        follows |= "follow" in found
        if role in (None, "unknown"):
            continue
        static = w.static
        if value is None:
            last = i >= len(words)
            value, static = ("", True) if last else (words[i].text, words[i].static)
            i += 1
        if role == "method":
            write |= static and value.upper() not in ("GET", "HEAD")
        elif role == "url":
            targets.append((value, static))
        elif role == "redirects":
            follow_cause = follow_cause if follows else followed
            follows = not (static and value.strip() == "0")
        write |= role in ("write", "config")
        far |= role in ("far", "config")
        far_cause = far_cause or (f"`{name}`" if role in ("far", "config") else "")
    cause = far_cause or (follow_cause if follows else "")
    return write, far or follows, targets, cause


def _http_writes(cmd: shell_cmd.Cmd) -> tuple[bool, str, str | None]:
    """Return whether cmd, an HTTP client's command, sends a write past loopback, why.

    Third, the one static URL it sends to when no option may take it elsewhere (a
    proxy option, a redirect, a file of options), else None: what a grant may name.

    curl and wget send to each word that is no option; httpie and xh take a method
    word first (with a URL after it), then the URL and request items, each `k=v`,
    `k:=v` or `@file` one a body (`k==v` a query, `k:v` a header), and so is what it
    reads on stdin (a pipe, a file, a here-string) unless told to ignore it. Loose,
    from text, only an upper-case method word or a URL-shaped word opens an httpie
    request: `from http import client` names none. A backslash keeps the character
    after it from being an item's separator: an escaped `:` leaves a body field.
    The why is set when every URL it names is local: what may take the write further
    (_http_parts' cause, else _proxied's), empty otherwise.
    """
    if cmd.name in ("curl", "wget"):
        write, far, urls, cause = _http_parts(cmd.name, cmd.words[1:])
    else:
        write, far, pos, cause = _http_parts("http", cmd.words[1:])
        args = cmd.argv[1:]
        ignored = {"-I", "--ignore-stdin"} & set(args) and not any(
            w.startswith("--no-ignore-s") for w in args
        )
        write |= not ignored and (
            cmd.after in ("|", "|&")
            or cmd.fed is not None
            or cmd.fed_text is not None
            or any(op in shell_cmd.INPUTS and w.text != "-" for op, w in cmd.redirects)
        )
        word = r"[A-Z]+" if cmd.loose else r"[A-Za-z]+"
        method = None
        if len(pos) > 1 and (not pos[0][1] or re.fullmatch(word, pos[0][0])):
            method, pos = pos[0], pos[1:]
        elif cmd.loose and not (
            pos and (not pos[0][1] or re.search(r"[.:/]", pos[0][0]))
        ):
            return False, "", None
        write |= method is not None and (
            method[1] and method[0].upper() not in ("GET", "HEAD")
        )
        urls, items = pos[:1], pos[1:]
        for text, static in items:
            unescaped = re.sub(r"\\.", "_", text, flags=re.DOTALL)
            if not static:  # a separator its expansions compute shows no body
                unescaped = re.sub(r"\$\{[^}]*\}|\$\([^)]*\)|`[^`]*`", "", unescaped)
            sep = re.search(r":=@?|==|=@?|@|:", unescaped)
            write |= sep is not None and sep[0] not in ("==", ":")
    one = urls[0][0] if len(urls) == 1 and urls[0][1] and not far else None
    cause = cause or _proxied(cmd)
    near = bool(urls) and all(map(_loopback, urls))
    # far is set only with its cause; a write with one, or to a URL not near, is held
    holds = write and (far or bool(cause) or not near)
    return holds, cause if write and near else "", one


def _proxied(cmd: shell_cmd.Cmd) -> str:
    """Return the proxy an HTTP client's cmd may send through past loopback, or "".

    A PROXY_VARS variable the line sets for it (commands._proxies: its assigns), or the
    hook's own environment holds, that is computed or not empty: a proxy on loopback
    may forward anywhere (a SOCKS tunnel). A no-proxy setting brings no request back.
    It is named by where it is set, never by its value (a proxy URL may hold a
    password).
    """
    for n, w in cmd.assigns:
        if n in PROXY_VARS and (w.text or not w.static):
            return f"the proxy variable `{n}` (the line)"
    for n in PROXY_VARS:
        if os.environ.get(n):
            return f"the proxy variable `{n}` (the hook's environment)"
    return ""


def _named(cmd: shell_cmd.Cmd) -> shell_cmd.Cmd:
    """Return cmd with its program read by name (program_name: `gh.exe` is `gh`).

    What it reads on stdin and the operator before it are kept: httpie sends them.
    """
    # the first word alone: argv reads every word, and a line may hold a thousand parts
    name = program_name(cmd.words[0].text) if cmd.words else ""
    if name == cmd.name:
        return cmd
    words = [shell_cmd.literal(name), *cmd.words[1:]]
    named = shell_cmd.Cmd(cmd.assigns, words, cmd.after)
    named.loose, named.fed, named.fed_text = cmd.loose, cmd.fed, cmd.fed_text
    named.redirects = cmd.redirects
    return named


def outward_kind(cmd: shell_cmd.Cmd) -> str | None:
    """Return the outward class of cmd: a forge, git, publisher, release or HTTP tool's.

    O1 a forge action, O2 a publish (a release tool's every run), O3 a remote ref
    deleted, O4 an HTTP write past loopback; None when it acts on nothing hosted. Its
    program is read by name (program_name: `gh.exe` is `gh`). An action that rests on
    a computed word alone, one the line's own assignments do not fill, is no class:
    the line runs. A computed body (Body) is no class here: line_state reads it as
    unknown.
    """
    cmd = _named(cmd)
    if cmd.name in PUBLISHERS:
        published = any(publish_word(cmd.name, w) for w in cmd.words[1:])
        return "O2" if published else None
    if cmd.name in FORGE_READS:
        writes = _forge_writes(cmd.name, cmd.argv[1:], loose=cmd.loose)
        return "O1" if writes else None
    if cmd.name in RELEASERS:
        return "O2"
    if cmd.name in HTTP_TOOLS:
        return "O4" if _http_writes(cmd)[0] else None
    # remote refs deleted by `git push`: --delete, -d (alone or grouped), --prune,
    # --mirror, or a refspec with no source (`:<ref>`, `+:<ref>`)
    g = shell_cmd.git_args(cmd)
    deletes = (
        bool(g)
        and g[1] == "push"
        and any(
            w in ("--delete", "--prune", "--mirror")
            or re.fullmatch(r"-[a-zA-Z]*d[a-zA-Z]*|\+?:.+", w)
            for w in (a.text for a in g[2])
        )
    )
    return "O3" if deletes else None


def _api_posts(
    tool: str, rest: Sequence[str], verb: Sequence[str], *, shaped: bool
) -> bool:
    """Return whether a `gh api` or `glab api` call POSTs a review comment or note.

    A field makes the call a POST unless a method says otherwise; a graphql query
    posts one when it names a review mutation. Shaped, only a review itself counts.
    """
    method, fields = _api_call(rest)
    if (method or ("POST" if fields else "GET")) != "POST":
        return False
    mutation, path = (
        (REVIEW_SHAPE_MUTATION, REVIEW_SHAPE_PATHS[tool])
        if shaped
        else (REVIEW_MUTATION, REVIEW_PATHS[tool])
    )
    if tool == "gh" and verb[1:2] == ["graphql"]:
        return any(mutation.search(f) for f in fields)
    after = rest[rest.index("api") + 1 :]
    # a field's `key=value` is no path
    paths = [w for w in after if not re.match(r"[\w\[\]]+=", w)]
    return any(path.search(w) for w in paths)


def review_post_cmd(cmd: shell_cmd.Cmd, *, shaped: bool = False) -> bool:
    """Return whether cmd, from a `gh` or `glab` word on, posts a review comment.

    Shaped, whether it posts a review itself: `gh pr review`, a POST to a pull
    request's reviews, a review mutation.
    """
    table = REVIEW_SHAPES if shaped else REVIEW_VERBS
    if cmd.name not in table:
        return False
    noun, verbs = table[cmd.name]
    rest = cmd.argv[1:]
    verb = _positional(rest)
    if cmd.loose:
        # words in no known order: the noun with a verb anywhere after
        last = {w: i for i, w in enumerate(rest)}
        if noun in last and any(last.get(v, -1) > rest.index(noun) for v in verbs):
            return True
    elif verb[:1] != ["api"]:
        return len(verb) > 1 and verb[0] == noun and verb[1] in verbs
    return "api" in rest and _api_posts(cmd.name, rest, verb, shaped=shaped)


@functools.cache
def _commands(command: str, cwd: str | None) -> list[shell_cmd.Cmd]:
    """Return the commands a Bash command runs, read once for every check."""
    cmds = bash_commands(command, cwd)
    return text_commands(command) if cmds is None else cmds


class Held(NamedTuple):
    """A Bash line's state, held: the class of the part held, its excerpt, and why.

    state is "unknown" when a part cannot be read, else "outward"; kind, the part's
    class (O1–O3, K1–K8); part, the excerpt a hold quotes: the part, then the segment
    of the line holding it (_excerpt); reason, REASONS'
    text for an unknown part, and for an O4 part whose URLs are all local, what may
    take its write to another host (_http_writes); else empty; line, the Bash line
    of every outward hold (empty for one read flat): held_actions reads each part's
    action from it, as reading the line starts no process.
    """

    state: Literal["outward", "unknown"]
    kind: str
    part: str
    reason: str
    line: str = ""


def _opt(args: Sequence[str], names: Sequence[str]) -> tuple[bool, str | None]:
    """Return whether args give an option of names, and its last value.

    As `--name value`, `--name=value`, `-x value` or `-xvalue`; the value is None when
    it is computed or missing.
    """
    found, value = False, None
    for i, w in enumerate(args):
        for n in names:
            long = n.startswith("--")
            if w == n:
                found, value = True, args[i + 1] if i + 1 < len(args) else None
            elif w.startswith(f"{n}=" if long else n):
                found, value = True, w[len(n) + 1 :] if long else w[len(n) :]
    return found, None if value is None or COMPUTED.search(value) else value


def _branch(here: str | None) -> str | None:
    """Return the branch checked out in here; None when detached or here is unknown."""
    if here is None:
        return None
    code, out = common.git(here, "symbolic-ref", "--short", "-q", "HEAD")
    return out if code == 0 and out else None


def _cwd_repo(here: str | None, tool: str) -> str | None:
    """Return here's repository: its one remote's one push URL, canonical, else None.

    A forge CLI (tool) acts on the remote's fetch URL and a grant names its push URL:
    None when the two name different repositories, or when the CLI resolves the
    remote to another one (`remote.<name>.<tool>-resolved` set, but not to `base`).
    """
    from . import grants

    if here is None:
        return None
    code, out = common.git(here, "remote")
    names = out.split()
    if code != 0 or len(names) != 1:
        return None
    key = f"remote.{names[0]}.{tool}-resolved"
    code, resolved = common.git(here, "config", "--get", key)
    if code != 1 and (code != 0 or resolved != "base"):  # 1: not set
        return None
    urls = common.push_urls(here, names[0], os.environ)
    if not urls or len(urls) != 1:
        return None
    code, fetch = common.git(here, "remote", "get-url", names[0])
    push = grants.canonical(urls[0])
    return push if code == 0 and grants.canonical(fetch) == push else None


def _forge_repo(c: shell_cmd.Cmd, here: str | None) -> str | None:
    """Return the repository a gh or glab command acts on, canonical, else None.

    gh's `-R`/`--repo` or `GH_REPO` as `[HOST/]OWNER/REPO`, its host else from
    `--hostname` or `GH_HOST`; glab's `-R` as `OWNER/REPO` or a URL, its host from
    `GITLAB_HOST` or `GITLAB_URI`: the line's own assignments first, then the hook's
    environment. An owner and repo with no host name none (the CLI's default host is
    never guessed), nor does a longer glab `-R` (a group path or a host: not told
    apart). With no owner and repo, the cwd repository's (_cwd_repo), unless the line
    names a host. A computed value names none, nor does a short cluster holding `R`
    after another letter (`-sR o/r`: the CLI's parser gives `R` the rest or the next
    word).
    """
    from . import grants

    rest = c.argv[1:]
    gh = c.name == "gh"
    hosts = ("GH_HOST",) if gh else ("GITLAB_HOST", "GITLAB_URI")
    clustered = any(re.fullmatch(r"-[A-Za-z]+R.*", w) for w in rest)
    if clustered or any(not w.static for n, w in c.assigns if n in ("GH_REPO", *hosts)):
        return None
    env = {**os.environ, **{n: w.text for n, w in c.assigns}}
    named, repo = _opt(rest, ("-R", "--repo"))
    if not named and gh and env.get("GH_REPO"):
        named, repo = True, env["GH_REPO"]
    flagged, host = _opt(rest, ("--hostname",))
    if not named:
        line_host = flagged or any(n in hosts for n, _ in c.assigns)
        return None if line_host else _cwd_repo(here, c.name)
    if repo is None or (flagged and host is None):
        return None
    if grants.SCHEME.match(repo):
        return grants.canonical(repo)
    host = host or next((env[n] for n in hosts if env.get(n)), None)
    match repo.split("/"):
        case [h, owner, name] if gh:
            host = h
        case [owner, name]:
            pass
        case _:
            return None
    if host and grants.SCHEME.match(host):
        host = urllib.parse.urlsplit(host).netloc
    named = bool(host and owner and name)
    return grants.canonical(f"https://{host}/{owner}/{name}") if named else None


def _forge_action(
    c: shell_cmd.Cmd, here: str | None, *, current: bool = True
) -> "list[grants.Action] | None":
    """Return a gh or glab command's actions: its FORGE_VERBS verb, repo, ref and item.

    The item is _forge_item's: a request's number, branch or URL, an issue's number;
    with none, gh's current branch's request (`@<branch>`, _current_request). A
    release's ref is its tag; a request's source branch and a run's ref come from
    REF_OPTIONS, a new request's else from the current branch. current is whether the
    current branch may be read: not for a part after the line's first outward one,
    which may have switched it. A CI run's item is its workflow, run or job word
    (_ci_item), an `api` write's its endpoint. What a merge or close also does is an
    action of its own (_forge_verb): a branch delete names the branch word of the
    request, None when the request is named by a number or by no word (the CLI
    deletes the request's head branch, which may differ from the local one; no grant
    covers it), a comment the same item. None when an option before the verb may take
    it (_opted), a word it needs is computed or may be an option's value, a request or
    issue verb's words are not all read (_accounted), the subcommand is unmapped, or a
    merge passes `--admin`.
    """
    from . import grants

    rest = c.argv[1:]
    mine = here if current else None
    url_repo, nxt = None, None
    # the positional words' indexes, as _positional reads them
    at = [
        i
        for i, w in enumerate(rest)
        if not w.startswith("-")
        and (i == 0 or rest[i - 1] not in ("-R", "--repo", "--hostname"))
    ]
    match at:
        case [n, *_] if rest[n] == "api":
            endpoint = _api_endpoint(rest) or ""
            names, ref, item = ["api-write"], None, endpoint.lstrip("/")
            ok = bool(endpoint) and not COMPUTED.search(endpoint)
        case [n, v, *more] if not _opted(rest):
            found = _forge_verb(c.name, rest[n], rest[v], rest[v + 1 :])
            # the first positional word after the verb: none when an option may take it
            nxt = rest[more[0]] if more else None
            before = rest[more[0] - 1] if more else ""
            if found is None:
                return None
            names, name = found, found[0]
            numbered = rest[n] in ("pr", "mr", "issue") and not name.endswith("-create")
            if (
                before.startswith("-")
                and "=" not in before
                and (numbered or name == "release")
            ):
                return None
            if numbered and not _accounted(c.name, rest[n], rest[v], rest[v + 1 :]):
                return None
            if name == "ci-run":
                ok_item, item = _ci_item(c.name, rest[v], rest[v + 1 :])
            else:
                ok_item, item, url_repo = _forge_item(c.name, rest[n], name, nxt, mine)
            ok_ref, ref = _forge_ref(c.name, name, nxt, rest[v + 1 :], mine)
            ok = ok_item and ok_ref
        case _:
            return None
    repo = (url_repo or _forge_repo(c, here)) if ok else None
    if not repo:
        return None
    worded = nxt is not None and item is not None and item.startswith("@")
    branch = item[1:] if worded and item else None
    also = {
        "delete-ref": grants.Action("delete-ref", repo, branch, None),
        "mr-comment": grants.Action("mr-comment", repo, None, item),
        "issue-comment": grants.Action("issue-comment", repo, None, item),
    }
    return [grants.Action(names[0], repo, ref, item)] + [also[n] for n in names[1:]]


def _accounted(tool: str, noun: str, verb: str, after: Sequence[str]) -> bool:
    """Return whether a request or issue verb's words after it name one item at most.

    Each word is the item, an option FORGE_OPTIONS lists with its value (the next
    word, `=`, or the rest of a short cluster), or a listed option that takes none.
    An option it does not list may take the next word, or none, so the CLI may act on
    that word too; `--` makes every word after it an item word: False for each.
    """
    values, flags = (
        set(s.split()) for s in FORGE_OPTIONS.get((tool, noun, verb), ("", ""))
    )
    values |= {"-R", "--repo"}
    items = 0
    words = iter(after)
    for w in words:
        if w.startswith("--"):
            opt = w.split("=", 1)[0]
            if opt not in values | flags:
                return False
            if opt in values and "=" not in w:
                _ = next(words, None)
        elif w.startswith("-") and w != "-":
            for i, ch in enumerate(w[1:], 2):
                if f"-{ch}" in values:
                    if i == len(w):
                        _ = next(words, None)
                    break
                if f"-{ch}" not in flags:
                    return False
        else:
            items += 1
    return items <= 1


def _forge_verb(
    tool: str, noun: str, verb: str, after: Sequence[str]
) -> list[str] | None:
    """Return the FORGE_VERBS verbs a forge subcommand does, its words after it read.

    `gh pr review` that approves (`--approve`, a short cluster with `a`) is
    `mr-approve`. A merge or close that also deletes the branch adds `delete-ref`, a gh
    close that comments (`--comment`, `-c`) adds its noun's comment verb:
    one grant must not carry a second act. None, so always asked: a merge with
    `--admin` (it passes the branch's protections), a review that requests changes
    (`--request-changes`, a short cluster with `r`) and a comment that deletes the last
    one (`--delete-last`): no grant verb names those acts.
    """
    name = FORGE_VERBS.get((tool, noun, verb))
    if name is None:
        return None
    if name == "mr-merge" and any(re.fullmatch(r"--admin(?:=.*)?", w) for w in after):
        return None
    unnamed = {
        "review": r"--request-changes(?:=.*)?|-[A-Za-z]*r.*",
        "comment": r"--delete-last(?:=.*)?",
    }.get(verb)
    if unnamed and any(re.fullmatch(unnamed, w) for w in after):
        return None
    approves = r"--approve(?:=.*)?|-[A-Za-z]*a.*"
    if verb == "review" and any(re.fullmatch(approves, w) for w in after):
        return ["mr-approve"]
    names = [name]
    deletes = r"--(?:delete-branch|remove-source-branch)(?:=.*)?|-[A-Za-z]*d.*"
    if name in ("mr-merge", "mr-close") and any(
        re.fullmatch(deletes, w) for w in after
    ):
        names.append("delete-ref")
    comments = r"--comment(?:=.*)?|-[A-Za-z]*c.*"
    if (
        tool == "gh"
        and name in ("mr-close", "issue-close")
        and any(re.fullmatch(comments, w) for w in after)
    ):
        names.append("mr-comment" if noun == "pr" else "issue-comment")
    return names


# a pull or merge request's web URL: its repository and number
REQUEST_URL = re.compile(
    r"(?P<repo>https?://.+?)(?:/pull|/-/merge_requests)/(?P<n>\d+)"
)


def _forge_item(
    tool: str, noun: str, name: str, nxt: str | None, here: str | None
) -> tuple[bool, str | None, str | None]:
    """Return whether a forge action's item is named, the item, and a URL's repository.

    A request or issue verb's number word (`!<n>`, `#<n>`, read by its noun; a request's
    prefix only as its CLI reads it: gh's `#`, glab's `!`); a request's web URL (`!<n>`
    on the URL's repository, which the CLI acts on); a gh request's branch word
    (`@<branch>`: gh finds it among the base repository's own requests), with none
    its current branch's (_current_request). A glab branch word, or none, names no
    item: glab may find a fork's request from a branch of that name. A create or
    another noun's verb has no item; a computed, glob or comma-list word names none.
    """
    from . import grants

    if noun not in ("pr", "mr", "issue") or name.endswith("-create"):
        return True, None, None
    if nxt is None:
        branch = _current_request(here) if tool == "gh" and noun != "issue" else None
        return branch is not None, f"@{branch}", None
    number = {"issue": "[!#]?", "pr": "#?", "mr": "!?"}[noun]
    if m := re.fullmatch(rf"{number}([0-9]+)", nxt):
        return True, ("#" if noun == "issue" else "!") + m[1], None
    url = REQUEST_URL.fullmatch(nxt)
    repo = grants.canonical(url["repo"]) if url else None
    unnamed = (
        noun == "issue"
        or COMPUTED.search(nxt) is not None
        or re.search(r"[*?\[\]{}~,]", nxt) is not None
        or not nxt
        or (repo is None and grants.SCHEME.match(nxt) is not None)
        or (url is None and tool != "gh")
    )
    if unnamed:
        return False, None, None
    return True, (f"!{url['n']}" if url else f"@{nxt}"), repo


def _current_request(here: str | None) -> str | None:
    """Return the branch gh takes a request from with no word, None when it may differ.

    The current branch (_branch), only when gh finds its request by that name in the
    remote it reads: its upstream unset or its own name (`branch.<b>.merge`), no push
    remote set (`branch.<b>.pushRemote`, `remote.pushDefault`), and its remote unset or
    the repository's one remote. Else gh may look up another branch, or a fork's.
    Local `git config` reads only.
    """
    branch = _branch(here)
    if here is None or branch is None:
        return None
    keys = ("merge", "remote", "pushRemote")
    found = [common.git(here, "config", "--get", f"branch.{branch}.{k}") for k in keys]
    found.append(common.git(here, "config", "--get", "remote.pushDefault"))
    code, remotes = common.git(here, "remote")
    if code != 0 or any(c not in (0, 1) for c, _ in found):  # 1: not set
        return None
    merge, remote, *pushes = [out if c == 0 else None for c, out in found]
    own = (
        merge in (None, f"refs/heads/{branch}")
        and pushes == [None, None]
        and (remote is None or remotes.split() == [remote])
    )
    return branch if own else None


def _ci_item(tool: str, verb: str, after: Sequence[str]) -> tuple[bool, str | None]:
    """Return whether a CI run's item is named, and the item.

    The workflow, run or job word: the first word after the verb that is no option and
    no ref or repository option's value. No grant names one, so the user is asked for
    it each time. With none, `glab ci run` runs the branch's pipeline (no item); the
    other verbs pick one as they run. Not named: that pick, and a run given CI_INPUTS
    (a short one inside a cluster or with its value attached too).
    """
    inputs = CI_INPUTS[tool]
    shorts = "".join(o[1] for o in inputs if not o.startswith("--"))
    takes = (*REF_OPTIONS[(tool, "ci-run")], "-R", "--repo")
    item, value = None, False
    for w in after:
        if w.partition("=")[0] in inputs or re.match(rf"-[^-=]*[{shorts}]", w):
            return False, None
        if value or w.startswith("-"):
            value = not value and w in takes
        elif item is None:
            item = w
    return item is not None or (tool, verb) == ("glab", "run"), item


def _forge_ref(
    tool: str, name: str, nxt: str | None, after: Sequence[str], here: str | None
) -> tuple[bool, str | None]:
    """Return whether a forge action's ref is named, and the ref.

    A release's tag word; a request's source branch and a run's ref by REF_OPTIONS, a
    new request's else the current branch; a run with none names the default branch
    (None). A computed ref names none.
    """
    given, ref = _opt(after, REF_OPTIONS.get((tool, name), ()))
    if name == "release":
        given, ref = True, nxt
    elif name == "mr-create" and not given:
        given, ref = True, _branch(here)
    return not given or (ref is not None and not COMPUTED.search(ref)), ref


def _delete_action(c: shell_cmd.Cmd, here: str | None) -> "grants.Action | None":
    """Return a `git push` delete's action: one ref on one URL git resolves (push_urls).

    The remote is the first positional word; the refs, `:<ref>` sources or the
    `--delete`/`-d` operands, `refs/heads/` or `refs/tags/` cut. None with no known
    directory (here), a git option (`-C`, `-c`, `--git-dir`), a push option but
    PUSH_OPTIONS', a computed word, a ref pushed beside the delete, or more than one URL
    or ref.
    """
    from . import grants

    g = shell_cmd.git_args(c)
    if g is None or g[0] or here is None:
        return None
    words = _push_words(g[2])
    if words is None:
        return None
    delete, pos = words
    refs: list[str] = []
    for s in pos[1:]:
        m = re.fullmatch(r"\+?:(.+)", s)
        if (delete and ":" in s) or not (delete or m):
            return None
        refs.append(re.sub(r"^refs/(?:heads|tags)/", "", m[1] if m else s))
    if not pos or len(refs) != 1:
        return None
    urls = common.push_urls(here, pos[0], os.environ)
    repo = grants.canonical(urls[0]) if urls and len(urls) == 1 else None
    return grants.Action("delete-ref", repo, refs[0], None) if repo else None


def _push_words(words: Sequence[shell_cmd.Word]) -> tuple[bool, list[str]] | None:
    """Return whether `git push`'s words delete (`--delete`, `-d`), and its positionals.

    None for a computed word or any option but PUSH_OPTIONS' (`--tags`, `--all`, `-o`,
    `--`): another ref may go beside the deleted one, or the positionals are not known.
    """
    delete, pos = False, list[str]()
    for w in words:
        t, name = w.text, w.text.partition("=")[0]
        if not w.static:
            return None
        if t.startswith("--"):
            valued = "=" in t and name != "--force-with-lease"
            if name not in PUSH_OPTIONS or valued:
                return None
            delete |= name == "--delete"
        elif t.startswith("-") and t != "-":
            if not re.fullmatch(r"-[dfvqn]+", t):
                return None
            delete |= "d" in t
        else:
            pos.append(t)
    return delete, pos


def _http_action(c: shell_cmd.Cmd) -> "grants.Action | None":
    """Return an HTTP write's action: the host of its one static http(s) URL, its path.

    None when it may send elsewhere (_http_writes' third value), or a URL glob
    (`{a,b}`, `[1-3]`) may name more than one.
    """
    from . import grants

    url = _http_writes(c)[2]
    if url is None or not re.match(r"(?i)https?://", url) or re.search(r"[][{}]", url):
        return None
    repo = grants.canonical(url)
    path = urllib.parse.urlsplit(url).path or "/"
    return (
        grants.Action("http-write", repo.partition("/")[0], None, path)
        if repo
        else None
    )


def _action(
    c: shell_cmd.Cmd, cwd: str | None, *, current: bool = True
) -> "list[grants.Action] | None":
    """Return what grants must name to cover outward part c (grants.Action), or None.

    One action per act the part does: a forge merge or close may also delete its branch
    or comment (_forge_action). cwd is the directory the line runs in, None when it may
    change it; current, whether its current branch is the one read (_forge_action).
    None for a part read loose (words in no known order, a body read word by
    word), a publish (no repository) and any part its readers name no action for. A
    part read from a script or run through a wrapper is not known to run in cwd: only
    a repository its own words name. A git call past its deadline names none: the hold
    stays.
    """
    if c.loose:
        return None
    here = None if c.origin or c.via else cwd
    named = _named(c)
    try:
        kind = outward_kind(named)
        if kind == "O1":
            return _forge_action(named, here, current=current)
        one = None
        if kind == "O3":
            one = _delete_action(named, here)
        elif kind == "O4":
            one = _http_action(named)
    except common.GitDeadlineError:
        return None
    return [one] if one else None


def held_actions(
    held: Held, cwd: str | None
) -> "list[tuple[str, grants.Action | None]] | None":
    """Return each outward part's excerpt and action of a held line, or None.

    One row per action of each outward part, in line order (_part_excerpts, _action);
    a part with no action, or one a proxy may carry (_proxied: what the client reads or
    where the body goes is then not what the hook resolves), gives None. None for a
    line held without its line, or one that fails the lone rule (_lone): what such a
    line sets or runs before or beside a part is not read here. cwd is the directory
    the line runs in, as it was read. A part after the first outward one names no
    item or ref from the current branch: the first may have switched it (a merge
    that deletes its branch). Only here does a hold's action run git (the remotes,
    their push URLs, the current branch): the check starts no process.
    """
    if not held.line:
        return None
    reading = read_line(held.line, cwd)
    parts = [c for c, _ in _outward_parts(reading)]
    if reading.unknown or not parts or not _lone(held.line, parts):
        return None
    rows: list[tuple[str, grants.Action | None]] = []
    for k, (excerpt, c) in enumerate(_part_excerpts(parts, held.line)):
        actions = None if _proxied(c) else _action(c, cwd, current=k == 0)
        rows += [(excerpt, a) for a in actions] if actions else [(excerpt, None)]
    return rows


# A simple command of a line: the operator before it ("" first), its words after its
# leading assignments, how many those were, and its redirects.
class _Simple(NamedTuple):
    after: str
    words: list[shell_cmd.Word]
    assigns: int
    redirects: list[tuple[str, shell_cmd.Word]]


LONE_OPS = frozenset({";", "&&", "||", "|", "|&", "\n"})
PIPES = frozenset({"|", "|&"})
# the operators a newline after them continues
CONTINUED = frozenset({"|", "|&", "&&", "||"})
# a compound command's words, and the builtins that run text or replace the shell
NOT_LONE = frozenset(
    {"{", "}", "!", "[[", "]]", "if", "then", "else", "elif", "fi", "case", "esac"}
    | {"for", "select", "while", "until", "do", "done", "function", "time", "coproc"}
    | {"eval", "source", ".", "exec"}
)
# forge reads that change the checkout or write files: a later bare step's branch,
# or the remotes it acts on, may then not be the ones the hook read
TREE_READS = frozenset({"checkout", "clone", "download"})


def _lone(line: str, parts: Sequence[shell_cmd.Cmd]) -> bool:
    """Return whether line runs its outward parts with nothing that changes them.

    The line's simple commands (_simples) are joined only by `;`, `&&`, `||`, a pipe or
    a newline: no subshell, group, compound command, function definition, heredoc,
    `&`, command or process substitution, `eval`, `source`, and no part through a
    wrapper (`via`: `timeout`, `trap`, `coproc` …) or read from other text. Each
    outward part is one simple command, as the reader read it; a part before an
    outward one, or an earlier stage of its pipeline, only reads (_reads_only); a
    stage after an outward one is a pipe filter (_pipe_filter); a part after the last
    outward one, past `;`, `&&` or `||`, is free. Every part up to the last outward
    one writes no file (_quiet); that one may, as a lone command could. An outward
    part before the last is a forge CLI's (O1): another's options may write a file
    (`curl -o`).
    """
    simples = _simples(line)
    if simples is None or any(c.via or c.origin or c.loose for c in parts):
        return False
    at: list[int] = []
    for c in parts:
        start = at[-1] + 1 if at else 0
        i = next(
            (
                i
                for i in range(start, len(simples))
                if [w.text for w in simples[i].words] == c.argv
            ),
            None,
        )
        if i is None:
            return False
        at.append(i)
    piped = False
    for i, s in enumerate(simples):
        piped = piped and s.after in PIPES
        if i in at:
            piped = True
            # a part but a forge CLI may write files through its own options
            forge = outward_kind(parts[at.index(i)]) == "O1"
            ok = i == at[-1] or (forge and _quiet(s.redirects))
        elif piped:
            ok = _pipe_filter(s)
        else:
            ok = i > at[-1] or _reads_only(s)
        if not ok:
            return False
    return True


def _simples(line: str) -> list[_Simple] | None:
    """Return line's simple commands (_Simple), None when one is no plain command.

    None for an operator off LONE_OPS (`&`, a parenthesis), a heredoc, a word with a
    substitution, a computed redirect target or command name, a leading assignment of
    a name off LONE_ASSIGNS or to a computed value, a command of assignments alone,
    and a NOT_LONE command word.
    """
    found = _split(line)
    simples: list[_Simple] = []
    for after, words, redirects in found or ():
        n = 0
        while n < len(words) and (m := ASSIGN.match(words[n].text)):
            if m[0] != f"{m[1]}=" or m[1] not in LONE_ASSIGNS or not words[n].static:
                return None
            n += 1
        if not words and not redirects:
            continue  # a `;` or newline that ends the line
        rest = words[n:]
        if not rest or not rest[0].static or rest[0].text in NOT_LONE:
            return None
        simples.append(_Simple(after, rest, n, redirects))
    return None if found is None else simples


Split = list[tuple[str, list[shell_cmd.Word], list[tuple[str, shell_cmd.Word]]]]


def _split(line: str) -> Split | None:
    """Return line's commands: the operator before each, its words and its redirects.

    None for an operator off LONE_OPS, a heredoc, a word with a substitution, or a
    computed or missing redirect target. A newline right after `|`, `|&`, `&&` or
    `||` continues the line, as bash reads it: the command keeps that operator.
    """
    found: Split = [("", [], [])]
    op: str | None = None
    for t in shell_cmd.scan(line)[0]:
        if isinstance(t, shell_cmd.Redirect):
            if t.startswith("<<") or op is not None:
                return None
            op = str(t)
        elif isinstance(t, str):
            if t not in LONE_OPS or op is not None:
                return None
            after, words, redirects = found[-1]
            if t != "\n" or words or redirects or after not in CONTINUED:
                found.append((t, [], []))
        elif t.subs or (op is not None and not t.static):
            return None
        elif op is not None:
            found[-1][2].append((op, t))
            op = None
        else:
            found[-1][1].append(t)
    return None if op is not None else found


def _quiet(redirects: Sequence[tuple[str, shell_cmd.Word]]) -> bool:
    """Return whether redirects write no file: input, `/dev/null`, a descriptor copy."""
    return all(
        op == "<"
        or w.text == "/dev/null"
        or (op.endswith("&") and re.fullmatch(r"-|\d+", w.text) is not None)
        for op, w in redirects
    )


def _runs_more(name: str, rest: Sequence[str]) -> bool:
    """Return whether a data program's words run a program or set a variable.

    An option of PROGRAM_OPTIONS, ripgrep's `--search-zip` or a short cluster with `z`
    (it runs a decompressor), printf's `-v` (it sets a variable the next part reads).
    """
    options = PROGRAM_OPTIONS.get(name, ())
    if name == "rg":
        options = (*options, "--search-zip")
    elif name == "printf":
        options = (*options, "-v")
    zipped = name == "rg" and any(re.match(r"-[^-]*z", w) for w in rest)
    return zipped or any(w.startswith(options) for w in rest if options)


def _reads_only(s: _Simple) -> bool:
    """Return whether s, run before an outward part, only reads and writes no file.

    A DATA_ONLY program that runs nothing more (_runs_more), or a forge read: a gh or
    glab noun and verb of FORGE_READS, off TREE_READS, of static words only.
    """
    name, rest = s.words[0].text, [w.text for w in s.words[1:]]
    if not _quiet(s.redirects):
        return False
    if name in DATA_ONLY:
        return not _runs_more(name, rest)
    verb = _positional(rest)
    reads = FORGE_READS.get(name, {}).get(verb[0]) if verb else None
    return (
        reads is not None
        and len(verb) > 1
        and verb[1] in reads
        and verb[1] not in TREE_READS
        and all(w.static for w in s.words)
        and not _forge_writes(name, rest)
    )


def _pipe_filter(s: _Simple) -> bool:
    """Return whether s, a stage after an outward part, is a read-only filter.

    A PIPE_FILTERS program with no assignment that runs nothing more (_runs_more) and
    writes no file; `cat` with no word (a file it names could be a device), as the push
    guard reads a filter of a push's output.
    """
    name, rest = s.words[0].text, [w.text for w in s.words[1:]]
    return (
        not s.assigns
        and name in PIPE_FILTERS
        and not (name == "cat" and rest)
        and not _runs_more(name, rest)
        and _quiet(s.redirects)
    )


def _held(command: str, cwd: str | None) -> tuple[Held, str] | None:
    """Return the line's Held and the held part's own words, None when it is local.

    The first outward action, else the first part the reader cannot read (or a
    computed body, K3): the hook holds only an outward part, so an unreadable part
    beside it, or in it (`npm publish $X`), must not hide it. A name the line's own
    assignment fills is read as its value (`R=gh; $R pr merge 1`). A part read from
    other text names its origin (shell_cmd.Cmd.origin). Every outward hold keeps its
    line, so each of its parts' actions can be read (held_actions). A line read flat
    with no outward part found is still held when an outward command name appears
    anywhere in its flat texts (_flat_name).
    """
    reading = read_line(command, cwd)
    if held := _outward_parts(reading):
        c, kind = held[0]
        found = " ".join(c.argv)
        cause = _http_writes(_named(c))[1] if kind == "O4" else ""
        part = _part_excerpts([c], command)[0][0]
        return Held("outward", kind, part, cause, command), found
    if named := _flat_name([t for u in reading.unknown for t in u.flat]):
        name, kind = named
        why = "too many readings" if reading.unknown[0].readings else "nested too deep"
        origin = f"read flat: {why}; `{name}` appears in it"
        return Held("outward", kind, _excerpt(name, command, origin), ""), name
    if reading.unknown:
        u = reading.unknown[0]
        reason = REASONS[f"{u.kind}-deep" if u.deep else u.kind]
        part = _excerpt(u.part, command, at=u.line_at)
        return Held("unknown", u.kind, part, reason), u.part
    if body := next((c for c in reading.cmds if isinstance(c, Body)), None):
        found = " ".join(body.argv)
        part = _excerpt(found, command, body.origin, _offset(body, command))
        return Held("unknown", "K3", part, REASONS["K3"]), found
    return None


def _flat_name(texts: Sequence[str]) -> tuple[str, str] | None:
    """Return the first outward command name in a line's flat texts, with its class.

    Matched anywhere, inside a longer word too: a line nested too deep to read is not
    written by hand, and there a name bash may join from pieces must not run unasked.
    A forge's name is O1, a publisher's or release tool's O2, an HTTP client's O4.
    """
    named = (
        *((n, "O1") for n in FORGE_READS),
        *((n, "O2") for n in (*PUBLISHERS, *sorted(RELEASERS))),
        *((n, "O4") for n in sorted(HTTP_TOOLS)),
    )
    return next(((n, k) for n, k in named if any(n in t for t in texts)), None)


def line_state(command: str, cwd: str | None = None) -> Held | None:
    """Return the Bash line's state when it is held: outward or unknown; None local."""
    held = _held(command, cwd)
    return held[0] if held else None


def outward_in(command: str, cwd: str | None = None) -> str | None:
    """Return the words of the part the command is held for, or None when local."""
    held = _held(command, cwd)
    return held[1] if held else None


def _excerpt(
    found: str,
    command: str,
    origin: str = "",
    at: int | None = None,
    cuts: list[int] | None = None,
) -> str:
    """Return found as a hold quotes it: then the segment it is in, where they differ.

    The segment is the element of the line's top-level list holding the offset at
    (_segment, from the line's cuts when given, else scanned); past EXCERPT into it,
    its head and the text from at are quoted. With no offset, or a segment that cannot
    be cut, the line's head: a heredoc before the part once hid it there. An excerpt
    alone once showed no gh at all. A part read from other text names its origin
    right after it, inside the code span pair the hook wraps the part in.
    """
    if at is not None and cuts is None:
        cuts = _cuts(command)
    segment, p = _quoted(command, at, cuts)
    shown = (
        f"{segment[:60]} … {segment[p : p + 55]}" if p > EXCERPT else segment[:EXCERPT]
    )
    excerpt = found[:EXCERPT]
    if origin:
        return f"{excerpt}` ({origin}) in `{shown}"
    return (
        excerpt if found in (segment, segment[:EXCERPT]) else f"{excerpt}` in `{shown}"
    )


def _quoted(command: str, at: int | None, cuts: list[int] | None) -> tuple[str, int]:
    """Return the text a part is quoted in, and the part's place there.

    Its segment (_segment), else the whole line collapsed: display text never decides
    whether a line holds, so a segment that cannot be cut quotes the line's head.
    """
    if at is not None and cuts is not None:
        try:
            return _segment(command, at, cuts)
        except Exception:  # noqa: BLE001, S110 — the excerpt falls back, the hold stands
            pass
    return " ".join(command.split()), 0


def _cuts(command: str) -> list[int] | None:
    """Return where shell_cmd.scan cuts the line's top-level lists, None on a raise."""
    cuts: list[int] = []
    try:
        _ = shell_cmd.scan(command, cuts=cuts)
    except Exception:  # noqa: BLE001 — the excerpt falls back, the hold stands
        return None
    return cuts


def _segment(command: str, at: int, cuts: Sequence[int]) -> tuple[str, int]:
    """Return the element of the line's top-level list holding at, and at's place in it.

    Between the line's cuts (a heredoc's body stays with its command), its list
    operator dropped and its whitespace collapsed; the place is at's in that collapsed
    text.
    """
    i = bisect.bisect_right(cuts, at)
    start = cuts[i - 1] if i else 0
    end = cuts[i] if i < len(cuts) else len(command)
    raw = command[start:end].rstrip()
    if end < len(command):
        raw = raw.removesuffix("&&").removesuffix("||").rstrip(";&\n")
    head = command[start:at]
    gap = 1 if head.strip() and head[-1].isspace() else 0
    place = len(" ".join(head.split())) + gap
    return " ".join(raw.split()), place


def _offset(c: shell_cmd.Cmd, command: str) -> int | None:
    """Return the offset in the line a part's excerpt quotes from, None when not known.

    Its first word's start when that word was read from the line, else the offset of
    the line's own command it was read from (line_at).
    """
    if c.words and c.words[0].source == command:
        return c.words[0].start
    return c.line_at


def _outward_parts(reading: Reading) -> list[tuple[shell_cmd.Cmd, str]]:
    """Return each outward part of a line's reading, in order, with its class."""
    return [
        (c, kind)
        for c in reading.cmds
        if not isinstance(c, Body) and (kind := outward_kind(c))
    ]


def _part_excerpts(
    parts: Sequence[shell_cmd.Cmd], command: str
) -> list[tuple[str, shell_cmd.Cmd]]:
    """Return each outward part of the line command, in order, with its excerpt.

    Only the parts a hold shows (_outward_parts gives every one); the line is scanned
    for its cuts once, not once a part.
    """
    cuts = _cuts(command) if parts else None
    return [
        (_excerpt(" ".join(c.argv), command, c.origin, _offset(c, command), cuts), c)
        for c in parts
    ]


def bash_call(event: Mapping[str, object]) -> tuple[str, str | None]:
    """Return a Bash call's command and its directory."""
    command = str((as_dict(event.get("tool_input")) or {}).get("command") or "")
    cwd = event.get("cwd")
    return command, cwd if isinstance(cwd, str) else None


def _active(entry: Mapping[str, object]) -> bool:
    """Return whether the registry entry's route marker still exists."""
    marker = entry.get("marker")
    return bool(marker and pathlib.Path(str(marker)).exists())


def outward(event: Mapping[str, object], entry: Mapping[str, object]) -> Held | None:
    """Return the state an active route's Bash command is held in (line_state)."""
    if event.get("tool_name") != "Bash" or not _active(entry):
        return None
    return line_state(*bash_call(event))


def review_post(
    event: Mapping[str, object], entry: Mapping[str, object]
) -> tuple[str, bool] | None:
    """Return the review comment an active route's tool call posts, if any (F104).

    A Bash command's `gh` or `glab` post, or an MCP tool whose name ends in
    `create_note`, with whether it posts a review itself (REVIEW_SHAPES), which the
    excerpt then quotes.
    """
    name = str(event.get("tool_name") or "")
    if not _active(entry):
        return None
    if name.startswith("mcp__") and name.endswith("create_note"):
        return name, False
    if name != "Bash":
        return None
    cmds = _commands(*bash_call(event))
    for shaped in (True, False):
        if found := next(
            (" ".join(c.argv) for c in cmds if review_post_cmd(c, shaped=shaped)), None
        ):
            return found[:EXCERPT], shaped
    return None
