# Template language reference

A template is ordinary text with three kinds of markup:

| Markup | Meaning |
|---|---|
| `$$name` | insert a variable, optionally transformed by filters |
| `{{ … }}` | a block: rendered once, or once per item of a list |
| `{{ KEYWORD … }}` | control flow: `IF`, `ELIF`, `ELSE`, `ENDIF`, `FOR`, `ENDFOR`, `SET`, `INCLUDE`, and `{{# comments #}}` |

All other text is copied as-is.

- [Variables](#variables)
- [Filters](#filters)
- [Arithmetic and dates](#arithmetic-and-dates)
- [Blocks and implicit iteration](#blocks-and-implicit-iteration)
- [Conditions](#conditions)
- [FOR, SET, INCLUDE, comments](#for-set-include-comments)
- [Whitespace rules](#whitespace-rules)
- [Escaping](#escaping)
- [Multi-file output](#multi-file-output)
- [Declaration files](#declaration-files)
- [Built-in variables](#built-in-variables)
- [Undefined variables and strict mode](#undefined-variables-and-strict-mode)

## Variables

```text
Hello $$name!                 → Hello Ada!
$$user.email                  → mapping access (JSON declarations, loop info)
$$ENV.HOME                    → environment variable
$${name}.txt                  → braces end the reference: "Ada.txt"
```

A name starts with a letter or `_` and continues with letters, digits and `_`.

Dotted segments are resolved at render time:

1. If the value is a mapping containing that key, take the key.
2. Otherwise, if a filter with that name exists, apply it.
3. Otherwise the segment is ordinary text.

So `$$file.txt` prints `report.txt`, and a sentence ending in `$$name.` keeps its full stop.

## Filters

Filters transform a value. Chain them with `.` or with `|`:

```text
$$name.upper                       ADA LOVELACE
$$name.snake                       ada_lovelace
$$name.upper.slice[0:3]            ADA
$$name | title | truncate[6]       Ada L…
$$names.upper.join[, ]             applied to every item of a list
```

Arguments go in square brackets and are taken literally. Brackets may nest, so `regex[[0-9]+]` works. Write a literal `]` as `\]`. Run `sanstr filters` for the full list with one-line descriptions:

| Group | Filters |
|---|---|
| Case | `lower` `upper` `title` `capitalize` `sentence` `swapcase` `camel` `pascal` `snake` `kebab` `constant` `slug` |
| Whitespace & shape | `trim` `ltrim` `rtrim` `ljust[w]` `rjust[w]` `center[w]` `zfill[w]` `truncate[n]` `repeat[n]` `indent[n]` `wrap[w]` |
| Lists & strings | `len` `count` `slice[a:b:c]` `at[i]` `first` `last` `reverse` `sort` `unique` `lines` `words` `chars` `split[sep]` `join[sep]` |
| Search | `replace[old->new]` `regex[pattern]` `resub[pattern->repl]` |
| Fallback | `default[text]` (alias `or`) |
| Numbers | `add[n]` `sub[n]` `mul[n]` `div[n]` `mod[n]` `abs` `round[d]` `int` `float` `commas` |
| Dates | `date[%d %b %Y]` (strftime codes) |
| Encodings | `json` `quote` `html` `url` `b64` `sha256` `md5` `escape` |
| Paths | `basename` `dirname` `stem` `ext` |

Notes:

- `len` counts characters in a string and items in a list. `count` counts items, treating a multi-line string as its non-empty lines.
- `regex[…]` returns group 1 if the pattern has a group, otherwise the whole match, and an empty string when nothing matches.
- Text filters applied to a list are applied to every item.
- A filter with a bad argument is a compile-time error with a location, e.g. `slice[a:b]`: "slice bounds must be integers".

## Arithmetic and dates

```text
$$age+5            30       (numbers, or numeric strings)
$$year-1           2023
$$date+30          2024-02-14   (ISO dates: ± days)
$$TODAY+7          one week from today
$$base+$$offset    8004     (+$$var adds when both are numeric)
```

When an operand is not numeric, the expression prints as text: with `app = "web"`, `$$app+1` prints `web+1`. `-$$var` is never subtraction, so `$$app-$$env` prints `web-prod`. To put a literal `-5` right after a number, end the reference with braces: `$${version}-5`. For other operations use the number filters (`mul`, `div`, `round`).

## Blocks and implicit iteration

`{{ body }}` renders its body with the surrounding whitespace trimmed. If the body refers to the singular of a list variable, the block repeats once per item:

```text
names = [Ada, Alan]

{{ Hello $$name! }}          →  Hello Ada!
                                Hello Alan!
```

A reference `$$x` looks, in order, for `xs`, `xes`, `x[-y]ies` (city → cities), common irregular plurals (person → people, child → children, …) and `x_list`. Iteration happens only when `x` itself is not defined, so an explicit `name` always wins over `names`.

Inside the block, `$$loop` describes the position:

| | |
|---|---|
| `$$loop.index` | 1, 2, … |
| `$$loop.index0` | 0, 1, … |
| `$$loop.first` / `$$loop.last` | true/false |
| `$$loop.length` | number of items |
| `$$loop.revindex` | items remaining, counting this one |

Several lists in one block are walked in lockstep, like a zip, and must be the same length:

```text
{{ $$name <$$email> }}     with names=[a,b], emails=[x,y]   →  a <x>
                                                                b <y>
```

Nested blocks give every combination:

```text
{{ $$size: {{ $$color }}[[, ]] }}     sizes=[S,M], colors=[red,blue]
→ S: red, blue
  M: red, blue
```

Items are joined with a newline by default. To change the separator, add a suffix right after `}}`:

| Suffix | Joins with |
|---|---|
| *(none)* or `\n` | newline |
| `\t` | tab |
| `\s` | space |
| `\0` | nothing |
| `[[, ]]` | any text, here `, ` |
| `\f` | form feed, which splits output into [separate files](#multi-file-output) |

Lists and ranges iterate item by item. A string iterates over its non-empty lines, each trimmed. To split a string differently, put a split directive in the block: `$$tags[[,]]` splits `tags` on commas. The directive itself prints nothing. Use `[[]]` to split into characters, `[[\s]]` for spaces, `[[\t]]` for tabs.

```text
tags = "red, green,blue"
{{ $$tags[[,]]#$$tag }}\s       →  #red #green #blue
```

## Conditions

```text
{{ IF $$age >= 18 }}adult{{ ELIF $$age >= 13 }}teen{{ ELSE }}child{{ ENDIF }}
```

| Operator | Meaning |
|---|---|
| `==` `!=` `<` `<=` `>` `>=` | numeric when both sides are numeric, otherwise text comparison |
| `in`, `not in` | list membership, or substring |
| `contains`, `startswith`, `endswith` | text tests (`contains` also works on lists) |
| `matches` | regular-expression search, e.g. `$$email matches "@example\.com$"` |
| `and` `or` `not` (also `&&` `\|\|` `!`) | logic; parentheses group |

Values in conditions can be `$$references` (filters and arithmetic allowed), `"strings"` or `'strings'`, numbers, `true`/`false`, and ranges such as `1...10` or `'a'...'z'`. Bare words are an error with a hint: `unknown name 'admin' — use $$admin for a variable or "admin" for text`.

Empty text, `0`, `false`, `no`, `off`, empty lists and undefined variables are false. Everything else is true. Comparing with `true`/`false` uses this boolean reading: `$$flag == false` is true for `"no"`.

Conditions are evaluated by a small interpreter, never by `eval`. `sanstr check` can prove that a branch is dead. See [theory §13](theory.md#13-static-analysis-sat-and-smt).

## FOR, SET, INCLUDE, comments

```text
{{ FOR item IN items }}…{{ ENDFOR }}             explicit loop; $$loop works here too
{{ FOR i IN 1...5 SEP ", " }}$$i{{ ENDFOR }}     → 1, 2, 3, 4, 5
{{ FOR w IN $$text[[\s]] }}…{{ ENDFOR }}         iterate a split string
{{ SET title = $$name.title }}                   define a variable for the rest of the scope
{{ INCLUDE "header.tmpl" }}                      inline another template (shares variables)
{{# anything, even across lines #}}              comment
```

- `FOR` takes a list variable, with or without `$$`, or any expression. The default separator is nothing, since the body supplies its own newlines.
- `INCLUDE` looks for the file relative to the including template, then in the current directory, then among saved templates. Include cycles are detected and reported.
- Keywords are upper case. A block starting with lowercase `if` is ordinary text.

## Whitespace rules

1. A block's body is trimmed at both ends: `{{ $$x }}` and `{{\n  $$x\n}}` render the same.
2. A tag alone on its line removes that whole line. This applies to IF/ELIF/ELSE/ENDIF, FOR/ENDFOR, SET, INCLUDE and comments, with only spaces or tabs around them on the line. So

   ```text
   {{ FOR p IN people }}
   - $$p
   {{ ENDFOR }}
   ```

   renders `- Ann\n- Bob\n` with no blank lines.
3. Everything else, including newlines after `}}`, is kept exactly.

## Escaping

Put a backslash before any reserved sequence to make it literal:

| Write | Get |
|---|---|
| `\$$` `\{{` `\}}` `\[[` `\]]` `\->` `\|` | the sequence itself |
| `\\` | `\`, only needed right before a reserved sequence |

A backslash before anything else is kept, so `C:\Users` needs no escaping. To include a whole file literally, run `sanstr escape file.txt > file.tmpl`: rendering the result gives back the original byte for byte (property-tested).

A `}}` with no matching `{{` is printed as text, with a warning suggesting `\}}`.

## Multi-file output

End a block with `\f` to make each item a separate document. With `-o DIR`, each document becomes a file. `--filename` is itself a template, rendered in each item's scope:

```console
$ sanstr render nginx.tmpl -d servers.txt -o conf/ --filename '$$environment.conf'
wrote 3 file(s) to conf/
```

Without `--filename`, files are called `output_1.txt`, `output_2.txt`, and so on. Names must be relative and stay inside `DIR`. Two documents with the same name are an error.

## Declaration files

```ini
# comments start with # or //
name     = "Ada \"the first\" Lovelace"    # double quotes: \n \t \" \\ escapes
path     = 'C:\raw\text'                   # single quotes: raw
title    = ''' spaces kept '''             # triple quotes: raw, spaces kept
bio      = ''''                            # multi-line: '''' or ''' or """ on its own
line one
line two
'''
tags     = [red, "light blue", 3]          # list of scalars
ports    = 8000...8003                     # integer range (stored lazily)
months   = 01...12                         # zero-padded
odd      = 1...9 step 2
letters  = a...z
week     = 2024-01-01...2024-01-07         # dates; step N = every N days
count    = 42            ratio = 0.75      # numbers
debug    = true                            # true/false/yes/no/on/off
url      = http://x.org/a#b                # '#' is a comment only after a space
```

- `-d PATH` loads a file or a directory. Directories are loaded recursively in sorted order, skipping hidden files, and later files override earlier ones.
- Files ending in `.json` are read as JSON objects, so nested objects work with `$$user.name`.
- `-D name=value` sets one variable using the same value syntax, e.g. `-D 'names=[a,b]'`.
- `sanstr vars -d FILE` shows what a file defines and with which types.

## Built-in variables

| | |
|---|---|
| `$$TODAY` | `2026-12-25` |
| `$$NOW` | `2026-12-25 14:03:00` (one value for the whole render) |
| `$$YEAR` | `2026` |
| `$$PWD` | current directory |
| `$$ENV.NAME` | environment variable; use `$$ENV.NAME \| default[x]` for a fallback |

## Undefined variables and strict mode

By default an undefined reference prints as its own source text, e.g. `$$nmae`, so the mistake is visible in the output, and sanstr warns:

```
warning: undefined variable(s) left as-is: nmae (did you mean 'name'?) — use --strict to make this an error
```

`--strict` (or `Template(..., strict=True)`) turns these into errors with a location. Inside conditions an undefined variable counts as empty.
