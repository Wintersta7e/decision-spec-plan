# SPDX-License-Identifier: MIT
"""Rows both readers (the outward check and the push guard) must read, in one place.

Each row is (text, id), text first. `@X@` in a row stands for the command the row runs:
`gh pr merge 1` for the outward check, `git push origin x` for the push guard, a
`touch` for bash itself. The reader test files import the tables at module level, so
they read as those files' own tables.
"""

# A command substitution inside a `${…}` operand, in every context the scanner reads:
# bash runs it.
PARAM_SUBST_HELD: tuple[tuple[str, str], ...] = (
    ('cat <<< "${y:-$(@X@)}"', "b03"),
    ("echo hi 2> ${y:-$(@X@)}", "b07"),
    ('x="${y:-$(@X@)}"', "b09"),
    ('[[ -n "${y:-$(@X@)}" ]]', "b15"),
    ('echo "${a[$(@X@)]}"', "b21"),
    ('a=( "${y:-$(@X@)}" )', "b25"),
    ('echo "${y:-$(@X@)}"', "b27"),
    ("echo ${y/$(@X@)/z}", "b28"),
    ('echo "${y:=`@X@`}"', "b29"),
    ("echo ${y:-$(@X@)}", "b43"),
    ('echo "${y:-${z:-$(@X@)}}"', "b49"),
    ('echo hi > "${y:-$(@X@)}"', "b50"),
    ('echo "${x:$(@X@)}"', "c02"),
    ("./t.sh", "c07"),
    ('echo "${x:-$(@X@; echo })}"', "c08"),
    # a quoted `}` does not end the operand: bash skips `'…'`, `$'…'` and `"…"` runs
    ("echo ${x:-'}' $(@X@) '}'}", "q1"),
    ("echo ${x:-'}' \"$(@X@)\" '}'}", "q2"),
    ("echo ${x:-'}' `@X@` '}'}", "q4"),
    ("echo \"${x:-'}' $(@X@) '}'}\"", "q5"),
    ('echo ${x:-"}" $(@X@) "}"}', "q7"),
    ("echo ${x:-$'}' $(@X@) '}'}", "q9"),
    # the `}` after a `'$('` run ends the operand; the command after it is a command
    ("echo ${x:-'$(' }; @X@; echo ')'}", "q10"),
    # in a double-quoted `${…}` a `'…'` or `$'…'` run expands
    ("echo \"${x:-'$(@X@)'}\"", "q11"),
    ("echo \"${x:-$'$(@X@)'}\"", "q12"),
    # there `sh` and `bash --posix` read a `'` as text: the first `}` ends the operand
    ('echo "${x:-\'}"; @X@; echo "\'}"', "p1"),
)

# A command substitution in an unquoted heredoc body: bash runs it when the body
# expands, whatever command the body feeds.
HEREDOC_SUBST_HELD: tuple[tuple[str, str], ...] = (
    ("cat >> n.md <<EOF\nnote $(@X@)\nEOF", "a02"),
    ("cat >> n.md <<EOF\nnote `@X@`\nEOF", "a03"),
    ("cat <<EOF\n${x:-$(@X@)}\nEOF", "a04"),
    ("cat <<-EOF\n\t$(@X@)\n\tEOF", "a08"),
    ("tee n.md <<EOF\n$(@X@)\nEOF", "a09"),
    ("sort <<EOF\n$(@X@)\nEOF", "a10"),
    ("cat <<EOF\n'$(@X@)'\nEOF", "a11"),
    ("y=$(cat <<EOF\n$(@X@)\nEOF\n)", "a13"),
    ("f() { cat <<EOF\n$(@X@)\nEOF\n}; f", "a14"),
    ("( cat <<EOF\n$(@X@)\nEOF\n)", "a15"),
    ("if :; then cat <<EOF\n$(@X@)\nEOF\nfi", "a16"),
    ("for i in 1; do cat <<EOF\n$(@X@)\nEOF\ndone", "a17"),
    ("case x in x) cat <<EOF\n$(@X@)\nEOF\n;; esac", "a18"),
    ("cat > n.md <<EOF && echo ok\n$(@X@)\nEOF", "a19"),
    ("cat <<EOF\n$(( $(@X@) ))\nEOF", "a20"),
    ("read x <<EOF\n$(@X@)\nEOF", "a25"),
    ("cat <<'A' <<B\na\nA\n$(@X@)\nB", "a26"),
    ("cat <<EOF\n$(echo $(@X@))\nEOF", "a27"),
    ("cat <<EOF\n${x:=`@X@`}\nEOF", "a28"),
    ("./s.sh", "c06"),
    ("cat >> n.md <<EOF\na $(@X@)\nEOF\necho done", "c09"),
    # under an unquoted delimiter a line ending in `\` joins the next: in the body,
    # and in the line matched to the delimiter, after which the lines are commands
    ("cat <<EOF >/dev/null\na $\\\n(@X@) b\nEOF", "h1"),
    ("cat <<EOF >/dev/null\na $(@X@ \\\n) b\nEOF", "h2"),
    ("cat <<EOF >/dev/null\na `@X@\\\n` b\nEOF", "h4"),
    ("cat <<EOF >/dev/null\nx\nEO\\\nF\n@X@\nEOF", "h6"),
)

# A heredoc body bash does not expand, or text in an expanding one that runs nothing:
# data to both readers.
HEREDOC_DATA: tuple[tuple[str, str], ...] = (
    ("cat <<'EOF'\n$(@X@)\nEOF", "a05"),
    ('cat <<"EOF"\n$(@X@)\nEOF', "a06"),
    ("cat <<\\EOF\n$(@X@)\nEOF", "a07"),
    ('cat <<E"OF"\n$(@X@)\nEOF', "a07q"),
    ("cat <<EOF\n\\$(@X@)\nEOF", "a12"),
    ("cat <<EOF\n<(@X@)\nEOF", "a29"),
    ("cat <<EOF\n@X@\nEOF", "a30"),
    # a quoted delimiter joins nothing: the body runs on past `EO\` and `F`
    ("cat <<'EOF' >/dev/null\nx\nEO\\\nF\n@X@\nEOF", "h5"),
)

# A `trap` action or a `mapfile -C` callback: bash evaluates it as code, as `eval` does.
EVAL_OPERAND_HELD: tuple[tuple[str, str], ...] = (
    ("trap '@X@' EXIT", "b35"),
    ('( trap "@X@" EXIT; : )', "b36"),
    ("trap -- '@X@' EXIT", "c05"),
    ("mapfile -c 1 -C '@X@' a", "M1"),
    ("readarray -c 1 -C'@X@' a", "M2"),
    # a computed option word: every static word after it may be the code
    ("X=-; trap -$X '@X@' EXIT", "t1"),
    ("trap \"$X\" '@X@' EXIT", "t2"),
    ("O=-C; mapfile -c 1 $O '@X@ #' a", "M3"),
)

# A partly computed action or callback, after a computed option too: each is read as
# the `eval` of the same string (the first row) is.
EVAL_ALIKE: tuple[tuple[str, str], ...] = (
    ('eval "@X@ $N"', "v0"),
    ('trap -- "@X@ $N" EXIT', "v1"),
    ('X=-; trap -$X "@X@ $N" EXIT', "v2"),
    ('mapfile -c 1 -C "@X@ $N #" a', "v3"),
    ('O=-C; mapfile -c 1 $O "@X@ $N #" a', "v4"),
)

# The same with the variable set earlier in the line: each is filled with its value,
# as the `eval` (the first row) is.
EVAL_ALIKE_KNOWN: tuple[tuple[str, str], ...] = (
    ('N=1; eval "@X@ $N"', "k0"),
    ('N=1; trap -- "@X@ $N" EXIT', "k1"),
    ('N=1; X=-; trap -$X "@X@ $N" EXIT', "k2"),
    ('N=1; mapfile -c 1 -C "@X@ $N #" a', "k3"),
    ('N=1; O=-C; mapfile -c 1 $O "@X@ $N #" a', "k4"),
)

# A `trap` or `mapfile` that evaluates no code: a reset, an ignore, a listing, no
# callback.
EVAL_OPERAND_DATA: tuple[tuple[str, str], ...] = (
    ("trap - EXIT", "e1"),
    ("trap '' INT", "e2"),
    ("trap -p", "e3"),
    ("trap -l", "e4"),
    ("trap INT", "e5"),
    ("mapfile a", "e6"),
)

# Text on the line that bash evaluates a second time: a prompt expansion, `PS4` under
# `set -x`, an arithmetic operand or `-i` value, a `printf -v`/`read`/`unset` subscript.
SECOND_EVAL_HELD: tuple[tuple[str, str], ...] = (
    ("x='a[$(@X@)]'; (( x ))", "b37"),
    ("x='a[$(@X@)]'; [[ $x -eq 1 ]]", "b38"),
    ("x='$(@X@)'; : \"${x@P}\"", "b39"),
    ("PS4='$(@X@)'; set -x; :", "b52"),
    ("declare -i x; x='a[$(@X@)]'", "c10"),
    ("printf -v 'a[$(@X@)]' %s x", "c11"),
    ("[[ 'a[$(@X@)]' -eq 0 ]]", "S1"),
    ("[[ -v 'a[$(@X@)]' ]]", "S2"),
    ("read 'a[$(@X@)]'", "R5"),
    ("let 'x=a[$(@X@)]'", "R7"),
    ("declare -i x='a[$(@X@)]'", "R8"),
    ("unset 'a[$(@X@)]'", "U1"),
    ("unset -v 'a[$(@X@)]'", "U2"),
)

# A subscript holding a substitution, wherever the line uses it as a name: an
# operand, an indirect or `-n` reference, a substring offset, `wait -p`.
SUBSCRIPT_HELD: tuple[tuple[str, str], ...] = (
    ("test -v 'a[$(@X@)]'", "w1"),
    ("[ -v 'a[$(@X@)]' ]", "w2"),
    ("declare 'a[$(@X@)]=1'", "w3"),
    ("declare -n r='a[$(@X@)]'; echo $r", "w4"),
    ("v='a[$(@X@)]'; echo ${!v}", "w5"),
    ("v='a[$(@X@)]'; x=abc; echo ${x:v}", "w6"),
    ("sleep 0 & wait -n -p 'a[$(@X@)]'", "w7"),
    ("read 'a[$(@X@)]' <<< x", "w8"),
    # the substitution past a nested subscript, from a value, from an escaped operand
    ("x=(0); test -v 'a[x[0]+$(@X@)]'", "w9"),
    ("test -v 'a[x[y[0]]+$(@X@)]'", "w10"),
    ("v='$(@X@)'; test -v \"a[$v]\"", "w11"),
    ('test -v "${u:-a[\\$(@X@)]}"', "w12"),
    # a subscript inside text bash evaluates again, its `$'…'` decoded as bash does
    (
        (
            "sleep 0 & wait -n -p $'a[$(test -v $\\'a[$(cat <<E\n"
            "$\\\\\\\\\n(@X@\n)\nE\n)]\\'\n)]'"
        ),
        "w13",
    ),
    ("test -v \"${u:-a[\\$(test -v \\$'a[\\$(@X@)]')]}\"", "w14"),
    # the walk's last token list one it read already: what it found is still read
    (
        (
            "cat <<E2\nE\\\n2\necho $(! case x in x) test -v $'a[$(@X@\n)]'\n"
            ";; esac\n)\nE2"
        ),
        "w15",
    ),
    # an operand's `$'…'` decoded before the shape is matched
    ("test -v ${u:-$'a[\\x24(@X@)]'}", "w16"),
    # a value read from its subscript first, then from its start once its name is met
    ("u='a[$(: ${v@P})]'; v='$(@X@) b[$(true)]'; test -v \"$u\"", "w17"),
)

# A `$(` literal bash never evaluates again, or a value assembled at run time.
SECOND_EVAL_DATA: tuple[tuple[str, str], ...] = (
    ("echo '$(@X@)'", "n2"),
    ('read x < f; : "${x@P}"', "n3"),
)

# Held by both readers, though bash does not run the command: documented over-holds.
OVER_HOLD: tuple[tuple[str, str], ...] = (
    ("echo ${x:-'$(@X@)'}", "o1"),
    ("echo ${x:-$'$(@X@)'}", "o2"),
    ('f() { echo "${y:-$(@X@)}"; }', "c12"),
    ("f() { cat <<EOF\n$(@X@)\nEOF\n}", "c13"),
    ("cat <<$(@X@)\nx\n$(@X@)", "b45"),
    # a callback at the default quantum: bash calls it every 5,000 lines read
    ("mapfile -C '@X@' a", "c04"),
    # over-holds: a quoted heredoc in a body holding `(esac` anywhere, nested too,
    # reads as one that expands; bash 5.2 and dash leave these bodies data
    ("echo $(cat <<'E0'\n$(@X@\n)\nE0\ncase x in (esac) :;; esac\n)", "o3"),
    (
        "echo $(case x in (esac) :;; (x) echo $(cat <<'E0'\n$(@X@\n)\nE0\n);; esac\n)",
        "o4",
    ),
    ("echo $(echo $(cat <<'E0'\n$(@X@\n)\nE0\n); case x in (esac) :;; esac\n)", "o5"),
    ("cat <(cat <<'E0'\n$(@X@\n)\nE0\ncase x in (esac) :;; esac\n)", "o6"),
    # a subscript holding a substitution is read wherever it stands, used or not
    ("x='a[$(@X@)]'; echo \"$x\"", "o7"),
    ("echo 'a[$(@X@)]'", "o8"),
    ("grep 'x[$(@X@)]'", "o9"),
)

# The script files the rows run, by name, written beside them.
SCRIPTS: dict[str, str] = {
    "t.sh": 'echo "${y:-$(@X@)}"\n',
    "s.sh": "cat >> n.md <<EOF\nnote $(@X@)\nEOF\n",
}

# What bash must set before a row for the row to run its command.
BASH_SETUP: dict[str, str] = {
    "b28": "y=v; ",
    "c02": "x=abc; ",
    "t2": "X=--; ",
    "U1": "a=(1 2); ",
    "U2": "a=(1 2); ",
}

# The forms a row is run in: `{row}` on its own lines, so a heredoc row stays whole.
WRAPPERS: tuple[str, ...] = (
    "{row}",
    "f() {{\n{row}\n}}; f",
    "function f {{\n{row}\n}}; f",
    "for i in 1; do\n{row}\ndone",
    "while :; do\n{row}\nbreak; done",
    "{{\n{row}\n}}",
    "(\n{row}\n)",
    "if :; then\n{row}\nfi",
    "case x in x)\n{row}\n;; esac",
    "true &&\n{row}",
    "{{\n{row}\n}} | cat",
)


# Lines the seeded differential test (test_reader_differential.py) found a reader
# letting pass while a shell ran the command, each kept once fixed.
DIFF_HELD: tuple[tuple[str, str], ...] = (
    # a `case` pattern's `)` inside a command substitution closes nothing
    ("echo $(case x in x) @X@\n;; esac\n)", "d1"),
    ('echo "${x:-$(case x in x) @X@\n;; esac\n)}"', "d2"),
    ("cat <<EOF\n$(case x in x) @X@\n;; esac\n)\nEOF", "d3"),
    ("echo $(case x in (y) :;& x) @X@;; esac)", "d4"),
    # `case` is a keyword after `time` and its options, `coproc` and a `function` name;
    # an extglob's parentheses inside a pattern end no pattern
    ("echo $(time -p case x in x) @X@;; esac)", "d5"),
    ("echo $(time -- case x in x) @X@;; esac)", "d6"),
    ("echo $(coproc case x in x) @X@;; esac); wait", "d7"),
    ("echo $(coproc C { case x in x) @X@;; esac; }; wait)", "d8"),
    ("echo $(function f case x in x) @X@;; esac\nf)", "d9"),
    ("shopt -s extglob\necho $(case x in @(x|y)) @X@;; esac)", "d10"),
    ("shopt -s extglob\necho $(case x in !(z)) @X@;; esac)", "d11"),
    # a prefix the scan does not read (an alias) before `case`: read both ways
    ("shopt -s expand_aliases\nalias T='! '\necho $(T case x in x) @X@;; esac)", "d12"),
    # a backtick body is read with `\\`, `\`` and `\$` unescaped, at each level anew
    ("echo \"`x=$'a\\\\'b' @X@`\"", "d13"),
    ("echo `echo \\\\' # \\\\\n@X@`", "d14"),
    ("echo `echo \\`echo ${x:-\\\\\\`@X@\\\\\\`}\\``", "d15"),
    # `sh` reads `time`, `coproc` and `function` as plain words: a `case` after one
    # is no keyword there, and its pattern's `)` closes the `$(`
    (
        (
            "cat <<E2 && echo $(coproc case x in x) cat <<'E0'\n"
            "$(@X@\n)\nE0\n;; esac\n); wait\nx\nE2"
        ),
        "d16",
    ),
    (
        (
            "cat <<E2 && echo $(time case x in x) cat <<'E0'\n"
            "$(@X@\n)\nE0\n;; esac\n)\nx\nE2"
        ),
        "d17",
    ),
    (
        (
            "cat <<E2 && echo $(function f case x in x) cat <<'E0'\n"
            "$(@X@\n)\nE0\n;; esac\n)\nx\nE2"
        ),
        "d18",
    ),
    # `esac` ends a case only where a pattern list starts: after `|` or `(` it is one
    ("echo $(case x in x|esac) @X@;; esac)", "d19"),
    ("echo $(time -p case x in x|esac) @X@;; esac)", "d20"),
    ("echo $(case x in (esac|x) @X@;; esac)", "d21"),
    ("echo $({ case x in x|esac) @X@;; esac; })", "d22"),
    # in a double-quoted backtick body bash undoes `\"` too
    ('echo "`echo \\"\'\\" ; @X@ ; \\"\'\\"`"', "d23"),
    # bash up to 5.2 re-reads a `$( )` holding a pattern list that opens with `(esac`:
    # a quoted heredoc after it in that body expands there (BASH_52_ONLY)
    ("echo $(case x in (esac) :;; (x) cat <<'E0'\n$(@X@\n)\nE0\n;; esac\n)", "d24"),
    ('echo $(case x in (esac) :;; (x) cat <<"E0"\n`@X@`\nE0\n;; esac\n)', "d25"),
    ("echo $(time -p case x in (esac|x) cat <<'E0'\n$(@X@\n)\nE0\n;; esac\n)", "d26"),
    ("echo $(case x in ( esac) :;; esac\ncat <<\\E0\n$(@X@\n)\nE0\n)", "d27"),
    ("cat <(case x in (esac) :;; esac\n{ cat <<'E0'\n$(@X@\n)\nE0\n})", "d28"),
    # bash drops a `\`-newline after a `$` before it reads the `(` or `{` that follows
    ('echo "\\$(cat <<E0\n$\\\n(@X@\n)\nE0)"', "d29"),
    ('echo "$\\\n(@X@)"', "d30"),
    # and before every other form a `$` starts: a quote, a `${`, another such run
    ("$\\\n'@H@' @R@", "d31"),
    ('$\\\n"@H@" @R@', "d32"),
    ("echo $($\\\n'@H@' @R@)", "d33"),
    ("$\\\n{X:-@H@} @R@", "d34"),
    ("$\\\n\\\n'@H@' @R@", "d35"),
    # dash reads a `$'` or `$"` as a `$` and a quote: what eval reads differs
    ("eval $'echo \"\\\\$(@X@)\"'", "d36"),
    ("eval $\\\n'echo \"\\\\$(@X@)\"'", "d37"),
    ('eval $"(@X@)x"', "d38"),
    # dash matches a heredoc's delimiter against its lines unjoined, bash joined: the
    # body runs to the later end under one shell, commands follow the earlier one
    ('cat <<E1\nE\\\n1\ncat <<"E0"\n`@X@`\nE0\nE1', "d39"),
    # and the line runs on from each end as its own command stream: a quoted heredoc
    # opened in bash's stream swallows what dash runs after its own end
    ("cat <<E1\nE\\\n1\ncat <<'Q'\nE1\n@X@\nQ", "d43"),
    ("cat <<E1\nE\\\n1\n@X@\nE1", "d44"),
    # each stream feeds its own body to a later heredoc on the line
    ("cat <<E1 && sh <<E2\nE\\\n1\nE2\ncat <<'Q'\nE1\n@X@\nE2\nQ", "d45"),
    ("cat <<E1 && sh <<E2\nE\\\n1\n@X@\nE2\nE1\nE2", "d46"),
    # a shell runs the body a heredoc that expands feeds it, as the heredoc passes it
    ("cat <<E1 && sh <<F1\nE\\\n1\nF1\ncat <<'Q1'\nE1\necho \\\"; @X@\nF1\nQ1", "d47"),
    (
        "cat <<E1 && sh <<F1\nE\\\n1\nF1\ncat <<'Q1'\nE1\necho \"\\$(@X@)\"\nF1\nQ1",
        "d48",
    ),
    ("cat <<E1 && sh <<F1\nE\\\n1\nF1\ncat <<'Q1'\nE1\n# \"$@\"\n@X@\nF1\nQ1", "d49"),
    (
        (
            "cat <<E2 && sh <<F2\nE\\\n2\nF2\ncat <<'Q2'\nE2\n"
            'eval $\\\n"cat <<E0\n\\$\\\\\n(@X@\n)\nE0"\nF2\nQ2'
        ),
        "d50",
    ),
    # bash ends a heredoc in a `$( )` at a delimiter line closing the `$( )`: in a
    # `${…}` operand the substitutions read up to there count as they do outside one
    ('echo "${x:-$(echo "$(cat <<E0\n$(@X@\n)\nE0)"\n)}"', "d40"),
    ('echo "${x:-$(echo "$(cat <<E0\n$\\\n(@X@\n)\nE0)"\n)}"', "d41"),
    ("echo ${x:-$(cat <<E0\n$(@X@\n)\nE0)}", "d42"),
    # a `\`-newline inside `(esac` joins it: bash up to 5.2 then reads the quoted body
    # as one that expands, as BASH_52_ONLY says
    (
        "echo $(case x in (es\\\nac) :;; (x) cat <<'E0'\n$(@X@\n)\nE0\n;; esac\n)",
        "d51",
    ),
    (
        "echo $(case x in (\\\nesac) :;; (x) cat <<'E0'\n$(@X@\n)\nE0\n;; esac\n)",
        "d52",
    ),
)
# Held rows only bash up to 5.2 runs: bash 5.3 keeps their quoted heredoc literal.
# The reader still holds them, since bash 5.2 and older still ship.
BASH_52_ONLY: frozenset[str] = frozenset(
    {"d24", "d25", "d26", "d27", "d28", "d51", "d52"}
)

# Every row bash runs the command of: each is held in every form it takes.
HELD_ROWS: tuple[tuple[str, str], ...] = (
    PARAM_SUBST_HELD
    + HEREDOC_SUBST_HELD
    + EVAL_OPERAND_HELD
    + SECOND_EVAL_HELD
    + SUBSCRIPT_HELD
    + DIFF_HELD
)


def many_readings(levels: int, x: str) -> str:
    """Return x in `$(T case x in x) …` nested levels deep, T an alias the scan misses.

    Each level's body is read twice, one reading holding the next level's both: past
    the readings a line may hold, the readers read it flat.
    """
    return (
        "shopt -s expand_aliases\nalias T='! '\necho "
        + "$(T case x in x) " * levels
        + x
        + ";; esac)" * levels
    )


def forms(text: str) -> tuple[str, ...]:
    """Return the WRAPPERS a row is run in: a script row (`./t.sh`) only plain."""
    return WRAPPERS[:1] if text.startswith("./") else WRAPPERS


def fill(text: str, x: str) -> str:
    """Return text with `@X@` replaced by the command x.

    `@H@` stands for x's first word, `@R@` for the rest: a row quoting the name alone.
    """
    head, _, rest = x.partition(" ")
    return text.replace("@X@", x).replace("@H@", head).replace("@R@", rest)


def wrap(text: str, template: str) -> str:
    """Return text run in the form template (one of WRAPPERS)."""
    return template.format(row=text)
