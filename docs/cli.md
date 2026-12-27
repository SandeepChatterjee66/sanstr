# Command-line reference

```text
sanstr [-q | -v] [--no-color] COMMAND [options]
python -m sanstr …               # same thing, without the installed script
```

| Command | Does |
|---|---|
| [`render`](#render) | Render a template with variables |
| [`replace`](#replace) | Find and replace in stdin, a file, or a tree |
| [`rename`](#rename) | Rename or copy files using glob captures |
| [`check`](#check) | Lint a template: syntax, undefined variables, dead branches |
| [`vars`](#vars) | Show what a declaration file defines |
| [`explain`](#explain) | Print the automaton behind a template, glob, word set, rule set or expression |
| [`filters`](#filters) | List template filters |
| [`diff`](#diff) | Line or word diff of two files (Myers' LCS algorithm) |
| [`escape` / `unescape`](#escape--unescape) | Make text render literally, and back |
| [`template`](#template) | Manage saved templates |
| `version` | Print the version |

Global options can go before or after the command:
- `-q`/`--quiet` prints only errors.
- `-v`/`--verbose` explains what is happening: chosen engine, files touched, variables loaded.
- `--no-color` turns off colour. Setting `NO_COLOR=1` does the same, and colour is also off when output is not a terminal.

Exit status:

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | An error, or findings from `check`, a possible collision from `explain rename`, or differences from `diff` |
| 2 | Bad usage |
| 130 | Interrupted (Ctrl-C) |

Errors name the file, line and column, show the line with a caret under the problem, and usually suggest a fix:

```text
sanstr: error: greeting.tmpl:3:1: IF opened here is never closed
    {{ IF $$admin }}
    ^
  hint: add {{ ENDIF }}
```

---

## render

```text
sanstr render [TEMPLATE] [-e TEXT] [-d PATH]... [-D NAME=VALUE]... [-o PATH] [--filename TEMPLATE] [--strict] [-n]
```

`TEMPLATE` can be a file, the name of a [saved template](#template), or `-` for stdin. Use `-e` to give the template inline.

| Option | Meaning |
|---|---|
| `-e, --expr TEXT` | Use `TEXT` as the template |
| `-d, --declaration PATH` | Declaration file (`.txt` syntax or `.json`), or a directory of them. Repeatable; later files win. |
| `-D, --define NAME=VALUE` | Set one variable. `VALUE` uses declaration syntax, so `-D 'ports=8000...8003'` and `-D 'names=[a, b]'` work. Overrides `-d`. |
| `-o, --output PATH` | Write to a file. For multi-document output, this is a directory. |
| `--filename TEMPLATE` | Name each document of multi-document output, e.g. `'$$env.conf'` |
| `--strict` | Make undefined variables an error. By default they are left in the output as typed, with a warning. |
| `-n, --dry-run` | Show what would be written, without writing |

```console
$ sanstr render welcome.tmpl -d people.txt
$ sanstr render -e '{{ $$n: $$n.zfill[3] }}' -D 'ns=1...3'
1: 001
2: 002
3: 003
$ sanstr render nginx.tmpl -d servers.txt -o out/ --filename '$$environment.conf'
```

A template whose top-level block ends in `}}\f` produces one document per iteration. `--filename` is rendered once per document, in the scope of that iteration, and every name must be distinct and stay inside the output directory. See [language.md § Multi-file output](language.md).

## replace

```text
sanstr replace [RULE]... [-f FILE] [-i PATH] [-o PATH | --in-place] [options]
```

A rule is `find->replace`. You can give any number of rules, and they are applied simultaneously in a single left-to-right pass. So `a->b b->a` swaps the two, and no replacement is ever re-scanned. When two rules match at the same place, the longer match wins. `sanstr explain rules` warns you when that can happen.

Rule syntax:
- Write `\->` for a literal arrow.
- Quote a side to keep its spaces, as in `"a "->"b "`.
- In a rules file (`-f`), write one rule per line. Lines starting with `#` are comments.

| Option | Meaning |
|---|---|
| `-i, --input PATH` | A file or directory. Omit it, or pass `-`, for stdin. |
| `-o, --output PATH` | Output file or directory (the tree is mirrored) |
| `--in-place` | Edit files where they are. Every write is atomic. |
| `--backup SUFFIX` | With `--in-place`, keep each original as `FILE` + `SUFFIX` |
| `-r, --regex` | Rules are Python regular expressions. The replacement may use `\1` and `\g<name>`. |
| `-I, --ignore-case` | Case-insensitive matching |
| `-w, --word` | Whole words only |
| `-p, --preserve-case` | Carry the matched case onto the replacement: `Foo→Bar`, `FOO→BAR`, `foo→bar`. Implies `-I`. |
| `--include GLOB` / `--exclude GLOB` | Filter files by glob. Repeatable. Globs containing `/` match the relative path; others match the file name. |
| `-n, --dry-run` | Report counts without writing |
| `--diff` | Print a unified diff of every change. Implies `--dry-run`. |
| `--only-changed` | With `-o DIR`, write only the files that changed |
| `-j, --jobs N` | Process files in N worker processes (`0` = all CPUs). This helps CPU-bound work such as regex rules over many files. For plain literal rules, disk I/O dominates and one process is usually fastest. |
| `--engine NAME` | Force a matching engine (see below) |
| `--encoding ENC` | Text encoding. Default `utf-8`. Bytes that do not decode survive unchanged. |

```console
$ echo "the colour of Colour" | sanstr replace 'colour->color' -p
the color of Color
$ sanstr replace -f british-to-american.txt -i docs/ --in-place --word --diff   # preview
$ sanstr replace -f british-to-american.txt -i docs/ --in-place --word --backup .orig
$ sanstr replace -r '(\w+)@example\.com->\1@example.org' -i users.csv -o users-new.csv
```

The following are never modified:
- binary files (a NUL byte in the first 8 KiB)
- `.git`, `.hg`, `.svn` and similar VCS directories
- the output directory itself, when it lies inside the input

Files larger than 32 MiB are streamed, so memory use stays bounded.

`auto` picks the fastest correct engine for the rules. The other engines exist for benchmarking and teaching:

| Engine | What it is | `auto` chooses it for |
|---|---|---|
| `builtin` | `str.replace` / `bytes.replace` (CPython's Two-Way + Horspool search) | One literal rule, no flags |
| `trie` | All literals compiled into one prefix-factored regex, run by the C regex engine | Several literal rules, or any flag |
| `regex` | One alternation of all rules | `--regex` |
| `aho` | Aho–Corasick automaton (lazy DFA) | Never; available on request |
| `kmp` | Knuth–Morris–Pratt, pure Python | Never; available on request |
| `horspool` | Boyer–Moore–Horspool, pure Python | Never; available on request |

All engines produce identical output. The test suite checks this. [engineering.md](engineering.md) has the measurements.

## rename

```text
sanstr rename 'PATTERN->TARGET' -i PATH (-o DIR | --in-place) [options]
```

Every wildcard in `PATTERN` is a capture. In `TARGET`:
- each `*` or `?` takes the next capture, in order
- `{N}` takes capture N (counting from 1)
- `{0}` is the whole matched name

Patterns without `/` match the file name. Patterns with `/` match the whole relative path.

| Glob | Matches |
|---|---|
| `*` | Any run of characters except `/` |
| `?` | One character except `/` |
| `**` | Anything, including `/` |
| `**/` | Zero or more directories |
| `[a-z]`, `[!0-9]` | A class, or its complement |
| `{jpg,png}` | Alternatives |
| `\*` | A literal `*` |

| Option | Meaning |
|---|---|
| `-i, --input PATH` | File or directory |
| `-o, --output DIR` | Copy into `DIR` under the new names. Unmatched files are copied too, unless you pass `--only-matching`. |
| `--in-place` | Rename where they are |
| `-I, --ignore-case` | Case-insensitive pattern |
| `--include` / `--exclude GLOB` | Filter files |
| `--force` | Allow overwriting existing files |
| `--prove` | Ask the SMT solver whether the rule can ever send two names to one, for any input. The answer is printed. The concrete plan is still validated against the real files, so a rule that can collide in theory runs only if no real files collide. |
| `-n, --dry-run` | Print the plan only. No output option is needed. |

```console
$ sanstr rename 'IMG_*.jpg->photo-*.jpg' -i photos/ -n
would rename 2 file(s)
IMG_1.jpg → photo-1.jpg
IMG_2.jpg → photo-2.jpg
$ sanstr rename 'IMG_*.jpg->photo.jpg' -i photos/ -n
sanstr: error: two files would be renamed to 'photo.jpg': 'IMG_1.jpg' and 'IMG_2.jpg'
  hint: the rule is not injective on these names; keep more of the name with another '*' capture
$ sanstr rename '*_*.txt->{2}-{1}.md' -i notes/ --prove -n
[z3 5.5.0] collision: '_-.txt' and '-_.txt' would both become '--.md'
```

The whole plan is validated before anything is touched. Validation fails if:
- two sources map to the same target
- a target exists and is not itself being moved away (unless you pass `--force`)
- two names differ only in case on a case-insensitive filesystem

In-place renames are ordered so that chains (`a→b`, `b→c`) and cycles (`a↔b`) work: each cycle is broken with one temporary name. If a rename fails part-way, the moves already made are rolled back.

## check

```text
sanstr check [TEMPLATE | -e TEXT] [-d PATH]... [-D NAME=VALUE]... [--solver z3|dpll]
```

Reports:
- syntax errors
- variables that are used but not declared (with did-you-mean suggestions), when declarations are given
- `IF`/`ELIF`/`ELSE` branches that can never be taken, whatever the values

The last check is a satisfiability question. Conditions are translated to a formula and handed to Z3 if it is installed, or to the built-in DPLL solver otherwise. The encoding over-approximates, so a branch is reported only when it is provably dead.

```console
$ sanstr check t.tmpl -d vars.txt
2 problem(s) [solver: z3 5.5.0]
t.tmpl: undefined variable 'nmae'
t.tmpl:1: ELIF #1 $$n > 9 is never reached (earlier conditions cover it)
```

Exit status is 1 when anything is found, which makes it usable in CI.

## vars

```text
sanstr vars FILE... [--json]
```

`sanstr vars FILE` and `sanstr vars -d FILE` do the same thing, and `-D NAME=VALUE` adds one variable.

Prints each variable with its type and value. Ranges and lists are shown expanded. `--json` gives machine-readable output.

```console
$ sanstr vars vars.txt
a      int        1
names  list       x, y
r      range      1, 2, 3
```

## explain

```text
sanstr explain template  FILE | -e TEXT    tokens (regular layer) and parse tree (context-free layer)
sanstr explain glob      GLOB [--vs GLOB] [--dot] [-I]
sanstr explain words     WORD...           Aho–Corasick automaton and the trie regex
sanstr explain rules     RULE... [-f FILE] [-r]   chosen engine and rule interactions
sanstr explain rename    'PATTERN->TARGET' injectivity proof or counterexample (SMT)
sanstr explain expr      EXPR              how a condition parses
```

`explain glob` prints the compiled regex and the minimal DFA. With `--vs`, it also gives the shortest example string in both patterns, in only the first, and in only the second. These come from a breadth-first search of the product automaton. `--dot` emits Graphviz:

```console
$ sanstr explain glob '*.txt' --vs 'report*'
  overlap      : e.g. 'report.txt'
  only first   : e.g. '.txt'
  only second  : e.g. 'report'
$ sanstr explain glob '*.{jpg,png}' --dot | dot -Tsvg > dfa.svg
```

## filters

Lists every template filter with its arguments, description and aliases. [language.md](language.md) has the same table.

## diff

```text
sanstr diff A B [--words] [-U N]
```

Prints a unified diff computed with Myers' O(ND) shortest-edit-script algorithm. `--words` diffs word by word instead of line by line. Exit status is 1 when the files differ, as with `diff(1)`.

## escape / unescape

```text
sanstr escape   [FILE] [-o OUT]
sanstr unescape [FILE] [-o OUT]
```

`escape` puts a backslash before every reserved sequence (`{{ }} $$ [[ ]] -> \`). The result renders back to the original text exactly. Use it to embed text that contains template syntax. `unescape` inverts it.

```console
$ echo '{{ $$x }}' | sanstr escape
\{{ \$$x \}}
```

## template

```text
sanstr template list
sanstr template show NAME
sanstr template create NAME [--from FILE] [--force]   # without --from: opens $EDITOR
sanstr template edit NAME
sanstr template delete NAME [-y]
sanstr template path NAME
```

A saved template can be used by name anywhere a template file is expected, for example `sanstr render NAME -d vars.txt` or `{{ INCLUDE "NAME" }}`.

Templates are stored in this location, in order of precedence:
1. `template_dir` in the config file
2. `$SANSTR_HOME/templates`
3. `~/.sanstr/templates`

The config file is `$SANSTRRC`, or `~/.sanstrrc` if that is unset. It is optional INI:

```ini
[DEFAULT]
template_dir   = ~/my-templates
default_editor = nvim          ; $VISUAL and $EDITOR take precedence
```

Nothing is created on disk until you save a template.

## Version 1 command forms

These still work and are translated to the new commands:

| 1.x | 2.0 |
|---|---|
| `sanstr file.tmpl --declaration=vars.txt` | `sanstr render file.tmpl -d vars.txt` |
| `sanstr process file.tmpl …` | `sanstr render file.tmpl …` |
| `sanstr 'old->new' --input=a.txt --output=b.txt` | `sanstr replace 'old->new' -i a.txt -o b.txt` |
| `sanstr 'old->new' --input=dir --output=out --mode=filename` | `sanstr rename 'old->new' -i dir -o out` |
