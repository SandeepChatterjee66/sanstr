# Cookbook

Short recipes for common jobs. Each one was run as shown.

## Generating text

### One config file per environment

```ini
# servers.txt
environments = [development, staging, production]
base_port = 8000
```

```text
{{
server {
    listen $$base_port+$$loop.index0;
    server_name $$environment.example.com;
}
}}\f
```

```console
$ sanstr render nginx.tmpl -d servers.txt -o out/ --filename '$$environment.conf'
wrote 3 file(s) to out/
```

The full version is in [examples/configs](../examples/configs).

### Test fixtures from a range

```console
$ sanstr render -e '{{ user$$n@example.com }}' -D 'ns=1...3'
user1@example.com
user2@example.com
user3@example.com
```

Ranges also work zero-padded (`001...100`), over letters (`a...z`) and over dates (`2026-01-01...2026-01-31`).

### SQL from CSV

Each line of a block is one item. `[[,]]` splits it into fields, and `.at[i]` picks one field:

```ini
# d.txt
rows = ''''
Ada,Lovelace,36
Alan,Turing,41
'''
```

```console
$ sanstr render -e "{{ INSERT INTO people VALUES ('\$\$row[[,]].at[0]', '\$\$row[[,]].at[1]', \$\$row[[,]].at[2]); }}" -d d.txt
INSERT INTO people VALUES ('Ada', 'Lovelace', 36);
INSERT INTO people VALUES ('Alan', 'Turing', 41);
```

### Constants from a list of names

```console
$ sanstr render -e '{{ $$name.constant = "$$name" }}' -D 'names=[max retries, base url]'
MAX_RETRIES = "max retries"
BASE_URL = "base url"
```

`camel`, `pascal`, `snake`, `kebab`, `constant` and `slug` all split words the same way. `parseHTTPResponse` becomes `parse`, `HTTP`, `Response`.

### A comma-separated list with "and"

```text
{{ {{ IF $$loop.last and not $$loop.first }}and {{ ENDIF }}$$name }}[[, ]]
```

With `names = [Ada, Alan, Grace]` this renders `Ada, Alan, and Grace`.

Inside an iteration, `$$loop.index`, `index0`, `first`, `last` and `length` are available.

### Show template syntax literally

```console
$ sanstr escape snippet.txt > snippet.escaped     # 'Use {{ $$name }}' → 'Use \{{ \$$name \}}'
$ sanstr render snippet.escaped
Use {{ $$name }} in templates
```

`render(escape(x)) == x` holds for every text, and the test suite checks it on random input.

## Find and replace

### Swap two words

```console
$ echo "yes no yes" | sanstr replace 'yes->no' 'no->yes'
no yes no
```

All rules are applied in one pass, so a replacement is never replaced again.

### Rename an identifier across a code base

```console
$ sanstr replace 'getUser->fetch_user' -w -i src/ --include '*.py' --diff
--- a/a.py
+++ b/a.py
-def getUser(): pass
+def fetch_user(): pass
 x = getUserName()
```

`-w` leaves `getUserName` alone. When the diff looks right, run it again with `--in-place`.

### Reformat dates with a regex

```console
$ echo "2026-12-25 and 2027-01-02" | sanstr replace -r '(\d{4})-(\d\d)-(\d\d)->\3/\2/\1'
25/12/2026 and 02/01/2027
```

### Spelling conversion with case preserved

```console
$ sanstr replace -f examples/rules/british-to-american.txt -w -p -i docs/ --in-place --backup .orig
```

`-p` turns `Colour` into `Color` and `COLOUR` into `COLOR`. `--backup .orig` keeps every original next to its new version.

### Thousands of replacements at once

Put them in one rules file. sanstr compiles all the literals into a single trie-shaped regex and scans each file once, so 2,000 rules take about as long as a handful. See [engineering.md](engineering.md). Run `sanstr explain rules -f rules.txt` first to see which rules overlap.

### A huge log file

```console
$ sanstr replace 'secret-token->[redacted]' -i app.log -o app.redacted.log
```

Files above 32 MiB are streamed in chunks, with matches handled across chunk boundaries. Memory use stays flat.

## Renaming

### Change an extension, any case

```console
$ sanstr rename '*.jpeg->*.jpg' -I -i photos/ --in-place     # a.JPEG → a.jpg, b.jpeg → b.jpg
```

### Sort files into folders by prefix

```console
$ sanstr rename '*-*.txt->{1}/{2}.txt' -i reports/ --in-place
renamed 2 file(s)                                  # 2026-report.txt → 2026/report.txt
```

Missing directories are created.

### Reorder parts of a name

```console
$ sanstr rename '*_*_*.csv->{3}_{1}_{2}.csv' -i data/ -n
```

### Make sure a rule can never collide

```console
$ sanstr explain rename 'IMG_*.jpg->photo-*.jpg'
result : injective
$ sanstr explain rename '*_*.txt->{2}-{1}.md'
result : collision
detail : '_-.txt' and '-_.txt' would both become '--.md'
```

Every run is also validated against the actual files before anything moves.

## Automation

### Lint every template in CI

```bash
for t in templates/*.tmpl; do sanstr check "$t" -d vars/ || exit 1; done
```

`check` exits 1 when it finds:
- a syntax error
- an undefined variable
- a branch that can never be taken

### From Python

```python
from pathlib import Path
from sanstr import Replacer, Template, load_declarations
from sanstr.engines.batch import replace_paths

variables = load_declarations(["vars/"])
Path("README.md").write_text(Template(Path("README.tmpl").read_text()).render(variables, strict=True))

report = replace_paths(Replacer([("2025", "2026")], word=True), Path("docs"), None, in_place=True)
print(f"{report.replacements} replacements in {len(report.changed)} files")
```

### A custom filter

```python
from sanstr import register_filter, render

@register_filter("money")
def money(value, _):
    "Format as $1,234.50"
    return f"${float(value):,.2f}"

render("$$x.money", x=1234.5)    # '$1,234.50'
```

[api.md](api.md) covers filter arguments and the other extension points.
