<h1 align="center">SanStr</h1>

<p align="center">
  <b>Automata and Lex can be cool. A fast string engine with simple usage, built on a formal language.</b><br>
  Generate text, rewrite code bases and rename thousands of files with one fast, safe command.<br>
  Templating, find-and-replace and renaming built on finite automata, pushdown parsers and SAT/SMT solvers.<br>
The full story, with each feature written as a formal automaton problem, is in <a href="docs/theory.md">docs/theory.md</a>.
</p>


<p align="center">
  <img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-blue">
  <img alt="Dependencies: none" src="https://img.shields.io/badge/dependencies-none-brightgreen">
  <img alt="Tests: 175" src="https://img.shields.io/badge/tests-175%20passing-brightgreen">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-lightgrey">
</p>

```console
$ sanstr render -e '{{ Hello $$name! }}' -D 'names=[Ada, Alan, Grace]'
Hello Ada!
Hello Alan!
Hello Grace!

$ sanstr replace 'yes->no' 'no->yes' <<< 'yes no yes'      # a true swap, in one pass
no yes no

$ sanstr rename 'IMG_*.jpg->photo.jpg' -i photos/ -n         # refuses to lose data
sanstr: error: two files would be renamed to 'photo.jpg': 'IMG_1.jpg' and 'IMG_2.jpg'

$ sanstr check report.tmpl -d data.json                      # an SMT solver lints your template
1 problem(s) [solver: z3 5.5.0]
report.tmpl:1: ELIF #1 $$n > 9 is never reached (earlier conditions cover it)
```

---

## The story behind SanStr

I built SanStr while working as a Research Engineer at OLA. My day-to-day work kept running into the same chores:
- generating 1,000+ source and destination paths to sync data between S3 locations
- making the same edit across a whole codebase
- turning lists of names into config files and scripts

Each time I reached for a shell loop or a throwaway script, my algorithmic curiosity woke up. These chores are textbook problems. Expanding a template is walking a parse tree. Many replacements at once is an Aho–Corasick automaton. "Will this rename lose a file?" is a question a SAT solver can answer exactly.

So I started applying the computer science I knew to build one engine that does these jobs properly. It started as a hobby project and grew from there. It now saves me real time in my own projects, both as a command-line tool and as a library other software can be built on.

The job that started it was S3 syncing. These 730 sync commands, one per region per day for a year, take one line:

```console
$ sanstr render -e '{{ FOR region IN regions SEP "\n" }}{{ aws s3 sync s3://raw/$$region/dt=$$day/ s3://curated/$$region/dt=$$day/ }}{{ ENDFOR }}' \
    -D 'regions=[ap-south-1, us-east-1]' -D 'days=2026-01-01...2026-12-31' > sync.sh
$ head -2 sync.sh
aws s3 sync s3://raw/ap-south-1/dt=2026-01-01/ s3://curated/ap-south-1/dt=2026-01-01/
aws s3 sync s3://raw/ap-south-1/dt=2026-01-02/ s3://curated/ap-south-1/dt=2026-01-02/
```

## Why SanStr?

Text chores are everywhere: config files for every environment, a rename across a repository, a folder of badly named photos, fixtures for a test suite. The usual tools each solve one of these, and each has sharp edges. SanStr does all three jobs, and it is designed to avoid the failures listed below.

| You want to… | The usual way | What goes wrong | SanStr |
|---|---|---|---|
| Swap two words | `sed 's/yes/no/g; s/no/yes/g'` | Rules run one after another, so you get `yes yes` | All rules apply simultaneously in one pass, so you get `no yes` |
| Apply 2,000 replacements | A loop of `sed` calls, or a huge regex | The loop is slow and rescans its own output; the regex backtracks | Rules are compiled into one trie automaton: 101 ms, against 2.97 s for a flat regex |
| Rename files by pattern | `mv` in a shell loop, `rename` | Two files map to one name and one silently disappears; `a↔b` swaps clobber | The whole plan is verified first (one-to-one, no overwrites, case-insensitive filesystems), then executed with rollback |
| Edit a tree in place | `sed -i` | A crash leaves half-written files; binary files and `.git` get mangled | Atomic writes, binary and VCS files skipped, invalid UTF-8 preserved byte for byte |
| Template some configs | A full template engine and its dependencies | Templates can run code; typos render silently | No `eval` anywhere. Typos get did-you-mean hints, and a solver proves which branches are dead |

It is one small tool in pure Python with no dependencies, so `pip install` is all the setup there is. It works as a CLI, and as a library whose engines you can reuse in your own code.

## What it does

- Templates have variables, about 65 filters (`$$name.snake`, `$$price.commas`), `IF`/`ELIF`/`ELSE`, `FOR`, `SET`, `INCLUDE`, JSON input, date arithmetic, and one output file per item. Iteration is implicit: if `names` is a list, `{{ Hi $$name! }}` repeats once per name, with no loop to write.
- Find and replace takes any number of literal or regex rules. Matching can be whole-word, case-insensitive, or case-preserving (`Colour→Color`, `COLOUR→COLOR`). Works on stdin, files and whole trees, with `--diff` previews, backups and parallel workers.
- Rename uses full globs with captures (`*`, `?`, `**`, `[a-z]`, `{jpg,png}`), reorders parts with `{2}-{1}`, and creates folders on demand. Chains and swaps are handled safely.
- `sanstr explain` shows the automaton behind any pattern, and the shortest string where two globs agree or differ. `--prove` asks Z3 whether a rename rule can *ever* collide, for any file name at all.

## Theory you can run

Every feature of SanStr is a classic problem from computer science, solved with the algorithm built for it. The speed, the safety guarantees and the error messages all come from this theory.

| Problem | Algorithm | What you get |
|---|---|---|
| Lexing templates | Regular language (Chomsky Type 3): one compiled scan for the 4 token starts | Plain text is skipped in C at ~190 MB/s |
| Parsing nested blocks | LL(1) pushdown automaton (Type 2) with an explicit stack; a Pratt parser for conditions | Linear time, no recursion limits, exact `line:col` errors, no `eval` |
| Glob patterns | Thompson NFA → subset construction → Hopcroft minimisation | A minimal DFA for every pattern; `explain glob` draws it |
| "Do these globs overlap?" | Product automaton + BFS | The shortest example in both, in only one, or in only the other |
| Many patterns at once | Aho–Corasick and trie-compiled regexes | 2,000 rules in a single left-to-right pass |
| Simultaneous substitution | Subsequential transducer, leftmost-longest | Swaps work, and output is never rescanned |
| Single-pattern search | KMP, Boyer–Moore–Horspool, CPython's Two-Way | ~1.2 GB/s, plus an online KMP for streams |
| Did-you-mean hints | Banded edit distance (DP) with Ukkonen's cut-off | `undefined variable 'nmae' (did you mean 'name'?)` |
| `--diff`, `sanstr diff` | Myers' O(ND) LCS | Minimal unified diffs |
| Case conversion | 4-state Mealy machine | `parseHTTPResponse` → `parse_http_response` |
| Safe in-place renames | Parallel-move sequentialisation, one temporary name per cycle | `a→b, b→a` just works, with rollback on failure |
| Dead `IF` branches | Tseitin + DPLL SAT, or Z3 SMT over strings and reals | A proof that a branch can never run |
| Rename collisions | Z3 string theory + CEGAR | A proof that the rule is one-to-one, or two concrete names that collide |



## Engineered for speed

Speed comes from choosing the right algorithm, then making sure the inner loop runs in C rather than in Python:

- Plain text is never touched in Python. The lexer finds token starts with one compiled search. The text between them is sliced, never iterated character by character.
- Files are decoded only when needed. A single literal replace runs `bytes.replace` directly on file bytes. This is correct because UTF-8 is self-synchronising, so a match can never start mid-character.
- Patterns are compiled once and run in C. Thousands of literals become one prefix-factored trie regex, so the C regex engine follows one branch per character instead of trying 2,000 alternatives.
- The common case is O(1). Scopes are linked dictionaries, so each loop item needs one small allocation. Integer ranges stay lazy. Compiled templates and globs are LRU-cached.
- Everything is bounded. Files over 32 MiB are streamed with bounded lookahead. DFA construction has a state budget. Solver queries have a timeout.
- Parallel workers are used only where they help. `--jobs N` runs a process pool with deterministic output order. Benchmarks show that it helps CPU-bound regex work, and it is off by default for I/O-bound work.

| Benchmark ([reproduce it](benchmarks/bench.py)) | Result |
|---|---|
| Single literal replace | **~1.2 GB/s** |
| Lexing prose templates | **~190 MB/s** |
| Rendering | **0.67 M items/s**, **61× faster** than SanStr 1.x with identical output |
| 2,000 rules, one pass | **101 ms**, **29× faster** than a flat regex |
| Directory of 400 × 50 KB files | **92 ms** (~220 MB/s end to end) |
| Regex rule over 200 × 200 KB files | 1.43 s at 1 worker → **0.52 s** at 8 |

Methods and caveats are in [docs/engineering.md](docs/engineering.md).

## Portable and reliable by design

- SanStr runs wherever CPython 3.9+ runs. It is pure standard library, with no compiled extensions and no runtime dependencies. Z3 is an optional extra for the strongest proofs, and without it SanStr falls back to its own SAT solver.
- It detects case-insensitive filesystems such as macOS and Windows defaults, walks directories in a deterministic order, and keeps file permissions on rewrite.
- Writes go to a temporary file and are moved into place in one atomic step. `--dry-run` and `--diff` work everywhere. Nothing is created in your home folder unless you save a template.
- Every error gives `file:line:col`, shows the line with a caret, and gives a hint.
- There are 175 tests, including cross-checks between independent engines:
  - regex, NFA simulation and minimal DFA must agree on every glob
  - the five literal replace engines must produce identical output
  - `render(escape(x)) == x` must hold on random input

## Install

```bash
pip install .                 # core: Python ≥ 3.9, no dependencies
pip install '.[solver]'       # + Z3 for SMT-backed proofs
python -m sanstr --help       # works without installing the script too
```

## Five-minute tour

**1. Put your variables in a declaration file**, a JSON file, or `-D name=value`:

```ini
# people.txt
names = ''''
Alice
Bob
'''
greeting = "Welcome"
ports    = 8000...8002        # ranges: numbers, 01...12, a...z, dates
```

**2. Write a template that refers to them with `$$`:**

```text
{{ FOR name IN names }}
$$greeting $$name.upper (#$$loop.index of $$loop.length)
{{ ENDFOR }}
```

```console
$ sanstr render welcome.tmpl -d people.txt
Welcome ALICE (#1 of 2)
Welcome BOB (#2 of 2)
```

The shorthand `{{ $$greeting $$name! }}` does the same without the loop: `$$name` is singular and `names` is a list, so the block repeats.

**3. Replace across a project, previewing first:**

```console
$ sanstr replace -f rules.txt -i src/ --word --diff                    # look
$ sanstr replace -f rules.txt -i src/ --word --in-place --backup .orig  # apply
```

**4. Rename with captures:**

```console
$ sanstr rename '*_*.txt->{2}-{1}.md' -i notes/ -o renamed/ --dry-run
a_b.txt → b-a.md
```

**5. Ask what a pattern means:**

```console
$ sanstr explain glob '*.txt' --vs 'report*'
  overlap      : e.g. 'report.txt'
  only first   : e.g. '.txt'
  only second  : e.g. 'report'
```

## Use it from Python

```python
from sanstr import Template, Replacer, Glob

Template("{{ Hello $$name! }}").render(names=["Ada", "Alan"])        # 'Hello Ada!\nHello Alan!'
Replacer([("colour", "color")], word=True, preserve_case=True).sub("Colour!")   # ('Color!', 1)
Glob("IMG_*.{jpg,png}").match("IMG_7.png")                             # ('7', 'png')
```

The layers can be used on their own:
- `sanstr.automata`: DFAs, globs, Aho–Corasick
- `sanstr.strings`: KMP, edit distance, Myers diff
- `sanstr.analysis`: SAT and SMT checks

See [docs/api.md](docs/api.md).

## Documentation

| | |
|---|---|
| [Getting started](docs/getting-started.md) | Tutorial from zero, with copy-paste examples |
| [Setup](docs/setup.md) | Creating the virtual environment from `requirements.txt`, running the tests |
| [Template language](docs/language.md) | Every construct, filter and declaration form |
| [Command line](docs/cli.md) | All commands and options |
| [Python API](docs/api.md) | Using and extending the engines from code |
| [Foundations](docs/theory.md) | Each feature as an automaton problem: regular and context-free languages, transducers, Aho–Corasick, KMP, DP, SAT/SMT |
| [Engineering](docs/engineering.md) | How sanstr is made fast and reliable, with benchmarks |
| [Cookbook](docs/cookbook.md) | Recipes for common jobs |
| [Changelog](CHANGELOG.md) | What changed in 2.0, including fixed bugs |

## Development

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt -e .   # see docs/setup.md
.venv/bin/python -m pytest              # 175 tests (Z3 tests skip if it is missing)
.venv/bin/python benchmarks/bench.py    # reproducible benchmarks
```

MIT licensed.
