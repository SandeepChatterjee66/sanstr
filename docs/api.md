# Python API

sanstr is a library first. The CLI is a thin layer over the modules below, and each layer can be used on its own.

```text
sanstr                       stable facade: Template, render, Replacer, Glob, escape, …
 ├── template                lexer (Type 3) → LL(1) pushdown parser (Type 2) → node tree → render
 ├── engines.replace         Replacer: literal/regex rules, simultaneous, streaming
 ├── engines.batch           replace_paths: trees, atomic writes, diff, processes
 ├── engines.rename          RenameRule → Plan → validate → sequentialize → execute
 ├── declarations            the declaration-file language
 ├── analysis                SAT (built-in DPLL) and SMT (Z3) checks
 ├── automata                CharSet, NFA/DFA, globs, Aho–Corasick, trie regexes
 ├── strings                 KMP, Horspool, edit distance, Myers diff / LCS
 └── text, escape, fs        case-conversion transducer, reserved-token escaping, safe I/O
```

Dependencies only point downward. `automata` and `strings` import nothing else from sanstr, so you can lift them into another project as they are.

Stability rules:
- Names exported from `sanstr` (the top-level package) follow semantic versioning.
- Module-level functions documented on this page are stable within 2.x.
- Anything whose name starts with `_` is private.

All errors derive from `sanstr.SanstrError`. Its `str()` is the same message the CLI prints, with location, caret and hint. Its attributes are `source`, `line`, `col`, `snippet` and `hint`.

| Exception | Raised for |
|---|---|
| `TemplateSyntaxError` | The template does not parse |
| `RenderError` | Rendering fails: a strict-mode undefined variable, a bad filter argument, and so on |
| `DeclarationError` | A declaration file does not parse |
| `PatternError` | An invalid glob, rule or regex |
| `PlanError` | An unsafe rename or replace plan, or output that would collide or escape its directory |

---

## Templates

```python
from sanstr import Template, render, compile_template

t = Template("{{ Hello $$name! }}")
t.render(names=["Ada", "Alan"])          # 'Hello Ada!\nHello Alan!'
t.render({"names": ["Ada"]}, strict=True)
t.references()                           # ['name']  (variables read, in order of first use)

render("$$x.upper", x="hi")              # one-off; uses compile_template's LRU cache
```

`Template(source, name="<template>", loader=None, strict=False)`

| Argument | Meaning |
|---|---|
| `name` | Appears in error messages |
| `loader(name, from_name) -> (source, resolved_name)` | Resolves `{{ INCLUDE "…" }}`. The CLI's loader looks up files and saved templates. Include cycles are detected. |
| `strict` | Makes undefined variables raise `RenderError`. Otherwise they render as written, and `t.last_undefined` lists them after each render. |
| `t.warnings` | Non-fatal parse warnings, such as a stray `}}` treated as text |

Values may be any Python objects:
- `str`, `int`, `float` and `bool`
- lists, tuples and `range`s
- dicts, read with `$$a.b`
- `datetime.date`

A string containing newlines iterates line by line, as declaration blocks do.

A template whose top-level block ends in `}}\f` yields one document per iteration:

```python
t = Template(r"{{ $$env }}\f")
t.render_documents(envs=["dev", "prod"], filename="$$env.conf")
# [('dev.conf', 'dev'), ('prod.conf', 'prod')]
```

`filename` is rendered in each document's own scope. The resulting names are checked to be relative, to stay inside the output directory, and to be unique. A violation raises `PlanError`.

For introspection:
- `t.tokens()` returns the output of the regular lexer.
- `t.dump()` returns the parse tree.
- `t.nodes` is the compiled node list.

### Custom filters

```python
from sanstr import register_filter, render

@register_filter("shout")
def shout(value, arg):
    "Upper-case and add !"
    return value.upper() + "!"

@register_filter("wrap", prepare=lambda raw: raw or "*", signature="wrap[chars]")
def wrap(value, chars):
    "Surround with chars (default *)"
    return f"{chars}{value}{chars}"

render("$$x.shout $$x.wrap[__]", x="hi")      # 'HI! __hi__'
```

`register_filter(name, *aliases, prepare=None, kind="str", signature="")` takes these arguments:
- `prepare(raw)` runs once, at compile time, on the bracket text. Use it to parse and validate arguments. It receives `None` when no brackets were given. Raise `TemplateSyntaxError` to reject an argument.
- `kind="str"` means the filter receives text and is mapped over each element of a list. Use `kind="any"` to receive the raw value, for example to work on a whole list.
- The docstring is what `sanstr filters` shows.

A filter must be registered before a template that uses it is compiled.

## Declarations

```python
from sanstr import parse_declarations, load_declarations

parse_declarations("names = [Ada, Alan]\nport = 8000...8002\n")
# {'names': ['Ada', 'Alan'], 'port': range(8000, 8003)}

load_declarations(["defaults.txt", "env/", "overrides.json"])   # later wins; directories sorted
```

Integer ranges stay lazy `range` objects. Ranges are capped at 5,000,000 items. `sanstr.declarations.parse_value(text)` parses a single right-hand side.

## Find and replace

```python
from sanstr import Replacer

r = Replacer([("colour", "color"), ("flavour", "flavor")], word=True, preserve_case=True)
r.sub("Colour and FLAVOUR, colourful")    # ('Color and FLAVOR, colourful', 2)
r.plan                                    # '2 literal(s) → prefix-factored trie regex in C, whole words'
```

`Replacer(rules, regex=False, ignore_case=False, word=False, preserve_case=False, engine="auto")`

| Method | Returns |
|---|---|
| `sub(text)` | `(new_text, count)` |
| `sub_bytes(data)` | `(new_bytes, count)`. This works on raw bytes when the rules allow it, and on UTF-8 without decoding. Returns `None` when the rules need decoding. |
| `stream(chunks, stats)` | Generator. Replaces across chunk boundaries with bounded lookahead. Requires `streamable`. Counts go into `stats["replacements"]`. |

All rules are applied simultaneously. When matches overlap, the leftmost wins, and among matches starting at the same place, the longest wins. `engine` is one of `auto`, `builtin`, `trie`, `regex`, `aho`, `kmp` or `horspool`. See [cli.md § Engines](cli.md#replace). `split_rule("a->b")` parses the CLI rule syntax.

### Files and trees

```python
from pathlib import Path
from sanstr.engines.batch import replace_paths

report = replace_paths(r, Path("docs"), None, in_place=True, include=["*.md"], backup=".orig", jobs=0)
report.replacements, [f.rel for f in report.changed], report.errors
```

`replace_paths(rep, input_path, output_path, *, in_place=False, dry_run=False, diff=False, include=(), exclude=(), backup=None, jobs=1, only_changed=False, encoding="utf-8")` returns a `Report`. Each `FileResult` in `report.results` has these fields:
- `rel`
- `status`: `changed`, `unchanged`, `binary`, `copied` or `error`
- `replacements`
- `diff`, set when `diff=True`
- `error`

## Renaming

```python
from pathlib import Path
from sanstr.engines.rename import RenameRule, make_plan, execute

rule = RenameRule("IMG_*.jpg", "photo-*.jpg")
rule.apply("IMG_0042.jpg")                 # 'photo-0042.jpg'
plan = make_plan(Path("photos"), rule)     # out_root=None → in place; raises PlanError if unsafe
plan.moves                                 # [('IMG_0042.jpg', 'photo-0042.jpg'), …]
execute(plan)                              # performs the moves (rolls back on failure)
```

`sanstr.engines.rename.sequentialize(moves)` is the general algorithm on its own. It turns a parallel assignment of names into a safe sequence of single moves, using one temporary name per cycle.

## Static analysis

```python
from sanstr import Template
from sanstr.analysis.checks import unreachable_branches, rename_injectivity, rule_interactions, solver_name

unreachable_branches(Template("{{ IF $$n > 5 }}a{{ ELIF $$n > 9 }}b{{ ENDIF }}"))
# [Finding(line=1, message='ELIF #1 $$n > 9 is never reached (earlier conditions cover it)')]

rename_injectivity("*_*.txt", "{2}-{1}.md")
# InjectivityResult(status='collision', detail="'_-.txt' and '-_.txt' would both become '--.md'", witness=(…))

rule_interactions([("cat", "dog"), ("category", "kind")])
# ["pattern 'cat' (rule 1) occurs inside 'category' (rule 2): where both match, the longer one wins"]

solver_name()        # 'z3 5.5.0', or 'built-in DPLL (…)' without Z3
```

`InjectivityResult.status` is one of:
- `injective`, which is proved
- `collision`, with a concrete `witness`
- `possible-collision`, when the pattern is ambiguous (for example `*_*`) and neither injectivity nor a real collision could be established
- `unknown`, when the solver gave up or Z3 is not installed

`sanstr.analysis.logic` exposes the propositional layer: `Not`, `And` and `Or` formulas, `tseitin(f)` for CNF, `dpll(cnf)`, and `satisfiable(f)`.

## Automata

```python
from sanstr import Glob
from sanstr.automata import fa
from sanstr.automata.glob import compile_glob

g = Glob("IMG_*.{jpg,png}")
g.match("IMG_7.png")                    # ('7', 'png')   one string per wildcard
Glob("**/*.py").matches_path("a/b/c.py")  # True

d = g.dfa()                             # minimal DFA (subset construction + Hopcroft)
len(d), d.accepts("IMG_x.jpg")          # (11, True)
print(d.table()); print(d.to_dot())

fa.compare(compile_glob("*.txt").ast(), compile_glob("report*").ast())
# {'both': 'report.txt', 'only_first': '.txt', 'only_second': 'report'}   shortest witnesses
```

You can also build automata directly from the AST nodes `fa.Eps`, `fa.Sym(CharSet)`, `fa.Cat`, `fa.Alt`, `fa.Star` and `fa.lit("abc")`. Use `fa.NFA.from_ast`, then `fa.DFA.from_nfa(nfa, limit=…)` and `.minimize()`. `fa.shortest_witness(a, b, want)` searches the product automaton for the shortest string whose acceptance by `a` and `b` satisfies `want(in_a, in_b)`.

Multi-pattern matching:

```python
from sanstr.automata.aho import AhoCorasick, trie_regex

ac = AhoCorasick(["he", "she", "hers"])
list(ac.finditer("ushers"))     # [(1, 4, 1)]  (start, end, pattern) — leftmost-longest, non-overlapping
list(ac.iter_all("ushers"))     # [(4, 1), (4, 0), (6, 2)]  every (end, pattern), overlaps included
ac.replace("ushers", ["H", "S", "X"])   # ('uSrs', 1)
trie_regex(["car", "cart", "care", "dog"])   # '(?:car(?:[et])?|dog)'
```

## String algorithms

```python
from sanstr.strings import (kmp_find_all, KMPMatcher, horspool_find_all, prefix_function,
                            edit_distance, did_you_mean, diff, lcs, unified_diff)

kmp_find_all("abababa", "aba", overlapping=True)   # [0, 2, 4]
horspool_find_all("abababa", "aba")                # [0, 4]
m = KMPMatcher("needle")                           # online: state survives across chunks
list(m.feed("hayne")), list(m.feed("edlehay"))     # ([], [3])  absolute start offsets

edit_distance("kitten", "sitting")                 # 3  (optimal string alignment)
edit_distance("kitten", "sitting", limit=1)        # 2  (anything > limit: stops early and returns limit + 1)
did_you_mean("uper", ["upper", "lower"])           # "did you mean 'upper'?"

lcs("ABCBDAB", "BDCABA")                           # ['B', 'D', 'A', 'B']
print("".join(unified_diff(a_lines, b_lines, "a", "b")))   # generator of diff lines
```

## Text and escaping

```python
from sanstr import text, escape, unescape

text.snake("HTTPServerError")      # 'http_server_error'
text.camel("hello world")          # 'helloWorld'
text.words("parseHTTPResponse2")   # ('parse', 'HTTP', 'Response2')
text.preserve_case("Foo", "bar")   # 'Bar'

escape("{{ $$x }}")                # '\\{{ \\$$x \\}}'
unescape(escape(s)) == s           # always True
render(escape(s)) == s             # always True
```

`sanstr.fs` provides `atomic_write(path, data)`, `is_binary(path)` and `walk(root, include, exclude)`, the same safe primitives the engines use.
