# Getting started

This tutorial takes about fifteen minutes. Every command can be pasted as is. The example files are in [`examples/`](../examples).

## 1. Install

```bash
git clone https://github.com/SandeepChatterjee66/sanstr && cd sanstr
python -m pip install .              # Python 3.9+, no dependencies
python -m pip install '.[solver]'    # optional: Z3, for the strongest static checks
sanstr version
```

If the `sanstr` script is not on your `PATH`, run `python -m sanstr` instead. For a virtual environment with pinned versions, tests and Z3, see [setup.md](setup.md).

## 2. Your first template

A template is ordinary text containing `$$name` references:

```console
$ sanstr render -e 'Hello $$name!' -D name=world
Hello world!
```

If you forget a variable, sanstr leaves the reference as written and warns you. Add `--strict` to make that an error:

```console
$ sanstr render -e 'Hello $$name!' --strict
sanstr: error: <inline>:1:7: undefined variable 'name'
    Hello $$name!
          ^
```

Filters follow a dot and can be chained:

```console
$ sanstr render -e '$$t.title | $$t.snake | $$t.slug | $$t.len' -D 't=Hello Big World'
Hello Big World | hello_big_world | hello-big-world | 15
```

`sanstr filters` lists all of them.

## 3. Variables in a file, and implicit iteration

Real templates take their variables from a declaration file. Here is [examples/greetings/people.txt](../examples/greetings/people.txt):

```ini
# Variables for welcome.tmpl
names = ''''
Alice
Bob
Charlie
'''
greeting = "Welcome"
department = "Engineering"
```

The `''''` … `'''` form is a multi-line block, and each line becomes one item. The template is [examples/greetings/welcome.tmpl](../examples/greetings/welcome.tmpl):

```text
{{ $$greeting $$name!
You are now part of the $$department team. }}
```

```console
$ cd examples
$ sanstr render greetings/welcome.tmpl -d greetings/people.txt
Welcome Alice!
You are now part of the Engineering team.
Welcome Bob!
You are now part of the Engineering team.
Welcome Charlie!
You are now part of the Engineering team.
```

There is no loop statement here. The block `{{ … }}` mentions `$$name`, which is not defined, but `names` is a list, so sanstr repeats the block once per name. Plurals such as `-s`, `-es`, `-ies` and common irregulars are recognised.

A suffix after `}}` sets the separator between repetitions:
- `\n` (the default)
- `\s`, a space
- `\t`, a tab
- `\0`, nothing
- `\f`, which starts a new file
- `[[, ]]`, any text you choose

```console
$ sanstr render -e '{{ $$tag }}[[, ]]' -D 'tags=[a, b, c]'
a, b, c
```

Declaration values can also be:
- numbers and booleans
- lists, as in `[a, b, c]`
- ranges, such as `1...10`, `001...100`, `a...z` and `2026-01-01...2026-01-07`

Use `sanstr vars FILE` to see how a file was understood. JSON files work too.

## 4. Conditions, loops and mappings

[examples/report/report.tmpl](../examples/report/report.tmpl) reads nested data from [data.json](../examples/report/data.json):

```text
{{ SET heading = $$title.title }}
# $$heading
Owner: $$owner.name.title ($$owner.team.upper)

{{ FOR item IN items }}
{{ IF $$item.value >= 1000 }}
- $$item.name.ljust[8]: $$item.value.commas (large)
{{ ELIF $$item.value < 10 }}
- $$item.name.ljust[8]: $$item.value (watch)
{{ ELSE }}
- $$item.name.ljust[8]: $$item.value
{{ ENDIF }}
{{ ENDFOR }}
```

```console
$ sanstr render report/report.tmpl -d report/data.json
# Quarterly Report
Owner: Ada Lovelace (ANALYTICS)

- revenue : 1,250,000 (large)
- churn   : 3 (watch)
- nps     : 61
```

A tag that sits alone on its line takes the whole line with it, so control structure leaves no blank lines behind. Conditions support:
- comparisons `== != < <= > >=`
- `and`, `or`, `not`
- `in` and `not in`
- `startswith`, `endswith`, `contains` and `matches` (a regex)

Conditions are parsed by sanstr itself and never evaluated as Python, so a template cannot run code.

## 5. Check a template before you use it

```console
$ sanstr check report/report.tmpl -d report/data.json
no problems found [solver: z3 5.5.0]
```

`check` reports:
- syntax errors
- misspelt variables
- branches that can never run

For example, `{{ IF $$n > 5 }}…{{ ELIF $$n > 9 }}` is flagged, because any `n > 9` was already caught by the first test. It finds these with a SAT/SMT solver. See [theory.md](theory.md) for the encoding.

## 6. One file per item

End a top-level block with `}}\f` to start a new document for each iteration, then name the documents with `--filename`:

```console
$ sanstr render configs/nginx.tmpl -d configs/servers.txt -o /tmp/nginx --filename '$$environment.conf'
wrote 3 file(s) to /tmp/nginx/
$ ls /tmp/nginx
development.conf  production.conf  staging.conf
```

Add `-n` to see what would be written without writing it.

## 7. Find and replace

Rules are written `find->replace`, and any number of them are applied at once:

```console
$ echo 'the colour of Colour' | sanstr replace 'colour->color' -p
the color of Color
```

`-p` carries the case over (`Colour→Color`, `COLOUR→COLOR`), and `-w` limits matches to whole words. For a whole project, keep the rules in a file, preview them as a diff, then apply them:

```console
$ sanstr replace -f rules/british-to-american.txt -i my-docs/ -w -p --diff          # look
$ sanstr replace -f rules/british-to-american.txt -i my-docs/ -w -p --in-place --backup .orig
```

These safeguards apply:
- Writes are atomic: a crash leaves either the old file or the new one, never half of each.
- Binary files and `.git` directories are skipped.
- Bytes that are not valid UTF-8 pass through unchanged.

## 8. Rename files

Every `*` in the pattern is a capture. In the target, `*` reuses captures in order, and `{1}`, `{2}`… pick them by number:

```console
$ sanstr rename 'IMG_*.jpg->photo-*.jpg' -i photos/ -n
would rename 2 file(s)
IMG_1.jpg → photo-1.jpg
IMG_2.jpg → photo-2.jpg
$ sanstr rename 'IMG_*.jpg->photo-*.jpg' -i photos/ --in-place
```

sanstr refuses plans that would lose data, before it touches anything:

```console
$ sanstr rename 'IMG_*.jpg->photo.jpg' -i photos/ -n
sanstr: error: two files would be renamed to 'photo.jpg': 'IMG_1.jpg' and 'IMG_2.jpg'
```

Swaps (`a→b`, `b→a`) and chains (`a→b`, `b→c`) are handled. Add `--prove` to have Z3 check that a rule is collision-free for *every* possible name, not just the files you have now.

## 9. Look inside

```console
$ sanstr explain glob '*.txt' --vs 'report*'
  overlap      : e.g. 'report.txt'
  only first   : e.g. '.txt'
  only second  : e.g. 'report'
$ sanstr explain template report/report.tmpl     # tokens and parse tree
$ sanstr explain words he she hers               # the Aho–Corasick automaton
```

## Where next

- [Template language](language.md) covers every construct and filter.
- [Command line](cli.md) covers every option.
- [Cookbook](cookbook.md) has recipes.
- [Python API](api.md) shows how to use sanstr from code and add your own filters.
- [Foundations](theory.md) and [Engineering](engineering.md) explain how it works and why it is fast.
