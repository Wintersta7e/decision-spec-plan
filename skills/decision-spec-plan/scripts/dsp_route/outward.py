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

import functools
import os
import pathlib
import re
import types
from collections.abc import Mapping, Sequence
from typing import Literal, NamedTuple

import shell_cmd

from . import common
from .commands import (
    HTTP_TOOLS,
    PROXY_VARS,
    PUBLISHERS,
    RELEASERS,
    Body,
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
) -> tuple[bool, bool, list[tuple[str, bool]]]:
    """Return an HTTP client's words read by its options (HTTP_OPTIONS[tool]).

    Whether they send a write (a body, or a static method other than GET or HEAD: a
    computed one shows none), whether
    the request may go past the hosts they name (a proxy, a name resolved elsewhere, a
    file of options or URLs, a redirect it may follow), and each word that may name a
    host, with whether it is static. Option clusters and `--opt=value` are read as
    their parts; an option the table does not know is unread, never a write.
    """
    write = far = False
    follows = tool == "wget"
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
        write |= "body" in found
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
            follows = not (static and value.strip() == "0")
        write |= role in ("write", "config")
        far |= role in ("far", "config")
    return write, far or follows, targets


def _http_writes(cmd: shell_cmd.Cmd) -> bool:
    """Return whether cmd, an HTTP client's command, sends a write past loopback.

    curl and wget send to each word that is no option; httpie and xh take a method
    word first (with a URL after it), then the URL and request items, each `k=v`,
    `k:=v` or `@file` one a body (`k==v` a query, `k:v` a header), and so is what it
    reads on stdin (a pipe, a file, a here-string) unless told to ignore it. Loose,
    from text, only an upper-case method word or a URL-shaped word opens an httpie
    request: `from http import client` names none. A backslash keeps the character
    after it from being an item's separator: an escaped `:` leaves a body field.
    """
    if cmd.name in ("curl", "wget"):
        write, far, urls = _http_parts(cmd.name, cmd.words[1:])
    else:
        write, far, pos = _http_parts("http", cmd.words[1:])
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
            return False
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
    far |= _proxied(cmd)
    return write and (far or not urls or not all(map(_loopback, urls)))


def _proxied(cmd: shell_cmd.Cmd) -> bool:
    """Return whether an HTTP client's cmd may send through a proxy past loopback.

    A PROXY_VARS variable the line sets for it (commands._proxies: its assigns), or the
    hook's own environment holds, that is computed or not empty: a proxy on loopback
    may forward anywhere (a SOCKS tunnel). A no-proxy setting brings no request back.
    """
    values = [(w.text, w.static) for n, w in cmd.assigns if n in PROXY_VARS]
    values += [(os.environ.get(n, ""), True) for n in PROXY_VARS]
    return any(text or not static for text, static in values)


def outward_kind(cmd: shell_cmd.Cmd) -> str | None:
    """Return the outward class of cmd: a forge, git, publisher, release or HTTP tool's.

    O1 a forge action, O2 a publish (a release tool's every run), O3 a remote ref
    deleted, O4 an HTTP write past loopback; None when it acts on nothing hosted. Its
    program is read by name (program_name: `gh.exe` is `gh`). An action that rests on
    a computed word alone, one the line's own assignments do not fill, is no class:
    the line runs. A computed body (Body) is no class here: line_state reads it as
    unknown.
    """
    # the first word alone: argv reads every word, and a line may hold a thousand parts
    name = program_name(cmd.words[0].text) if cmd.words else ""
    if name != cmd.name:
        named = shell_cmd.Cmd(cmd.assigns, [shell_cmd.literal(name), *cmd.words[1:]])
        named.loose = cmd.loose
        cmd = named
    if cmd.name in PUBLISHERS:
        published = any(publish_word(cmd.name, w) for w in cmd.words[1:])
        return "O2" if published else None
    if cmd.name in FORGE_READS:
        writes = _forge_writes(cmd.name, cmd.argv[1:], loose=cmd.loose)
        return "O1" if writes else None
    if cmd.name in RELEASERS:
        return "O2"
    if cmd.name in HTTP_TOOLS:
        return "O4" if _http_writes(cmd) else None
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
    class (O1–O3, K1–K8); part, the excerpt a hold quotes (_excerpt); reason, REASONS'
    text for an unknown part, empty for an outward one.
    """

    state: Literal["outward", "unknown"]
    kind: str
    part: str
    reason: str


def _held(command: str, cwd: str | None) -> tuple[Held, str] | None:
    """Return the line's Held and the held part's own words, None when it is local.

    The first outward action, else the first part the reader cannot read (or a
    computed body, K3): the hook holds only an outward part, so an unreadable part
    beside it, or in it (`npm publish $X`), must not hide it. A name the line's own
    assignment fills is read as its value (`R=gh; $R pr merge 1`).
    """
    reading = read_line(command, cwd)
    for c in reading.cmds:
        if not isinstance(c, Body) and (kind := outward_kind(c)):
            found = " ".join(c.argv)
            return Held("outward", kind, _excerpt(found, command), ""), found
    if reading.unknown:
        u = reading.unknown[0]
        reason = REASONS[f"{u.kind}-deep" if u.deep else u.kind]
        return Held("unknown", u.kind, _excerpt(u.part, command), reason), u.part
    if body := next((c for c in reading.cmds if isinstance(c, Body)), None):
        found = " ".join(body.argv)
        return Held("unknown", "K3", _excerpt(found, command), REASONS["K3"]), found
    return None


def line_state(command: str, cwd: str | None = None) -> Held | None:
    """Return the Bash line's state when it is held: outward or unknown; None local."""
    held = _held(command, cwd)
    return held[0] if held else None


def outward_in(command: str, cwd: str | None = None) -> str | None:
    """Return the words of the part the command is held for, or None when local."""
    held = _held(command, cwd)
    return held[1] if held else None


def _excerpt(found: str, command: str) -> str:
    """Return found as a hold quotes it: then the command it is in, where they differ.

    An excerpt alone once showed no gh at all.
    """
    line = " ".join(command.split())
    excerpt = found[:EXCERPT]
    return (
        excerpt
        if found in (line, line[:EXCERPT])
        else f"{excerpt}` in `{line[:EXCERPT]}"
    )


def _bash(event: Mapping[str, object]) -> tuple[str, str | None]:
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
    return line_state(*_bash(event))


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
    cmds = _commands(*_bash(event))
    for shaped in (True, False):
        if found := next(
            (" ".join(c.argv) for c in cmds if review_post_cmd(c, shaped=shaped)), None
        ):
            return found[:EXCERPT], shaped
    return None
