"""Command-line interface.

Every command is a thin shell over the library: parse arguments, call an
engine, print a report.  Data goes to stdout, diagnostics to stderr, and the
exit status is 0 on success, 1 on errors (or findings, for ``check``) and 2
on usage errors.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import __version__
from .declarations import load as load_declarations, parse_assignment
from .errors import SanstrError
from .escape import escape, unescape
from .store import TemplateStore
from .strings import did_you_mean

COMMANDS = ("render", "replace", "rename", "escape", "unescape", "check", "vars", "explain", "filters",
            "diff", "template", "version", "process")

# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


class UI:
    def __init__(self, quiet: bool = False, verbose: bool = False, color: Optional[bool] = None) -> None:
        self.quiet, self.verbose = quiet, verbose
        if color is None:
            color = sys.stderr.isatty() and not os.environ.get("NO_COLOR")
        self.color = color

    def _c(self, code: str, s: str) -> str:
        return f"\033[{code}m{s}\033[0m" if self.color else s

    def info(self, msg: str) -> None:
        if not self.quiet:
            print(msg, file=sys.stderr)

    def detail(self, msg: str) -> None:
        if self.verbose:
            print(self._c("2", msg), file=sys.stderr)

    def warn(self, msg: str) -> None:
        print(self._c("33", "warning: ") + msg, file=sys.stderr)

    def error(self, msg: str) -> None:
        print(self._c("31;1", "sanstr: error: ") + msg, file=sys.stderr)

    def diff(self, text: str) -> None:
        tty = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        for line in text.splitlines(keepends=True):
            if tty and line.startswith("+") and not line.startswith("+++"):
                line = f"\033[32m{line.rstrip(chr(10))}\033[0m\n"
            elif tty and line.startswith("-") and not line.startswith("---"):
                line = f"\033[31m{line.rstrip(chr(10))}\033[0m\n"
            elif tty and line.startswith("@@"):
                line = f"\033[36m{line.rstrip(chr(10))}\033[0m\n"
            sys.stdout.write(line)


def _read_input(path: Optional[str]) -> str:
    if path in (None, "-"):
        data = sys.stdin.buffer.read()
    else:
        try:
            data = Path(path).read_bytes()
        except OSError as e:
            raise SanstrError(f"cannot read {path}: {e.strerror}")
    return data.decode("utf-8", "surrogateescape")


def _write_output(path: Optional[str], text: str) -> None:
    data = text.encode("utf-8", "surrogateescape")
    if path in (None, "-"):
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
    else:
        from .fs import atomic_write
        atomic_write(Path(path), data)


# ---------------------------------------------------------------------------
# Template resolution
# ---------------------------------------------------------------------------


def _loader(store: TemplateStore):
    def load(name: str, from_name: str) -> Tuple[str, str]:
        candidates = []
        if from_name and not from_name.startswith("<") and from_name != "-":
            candidates.append(Path(from_name).parent / name)
        candidates.append(Path(name))
        for c in candidates:
            if c.is_file():
                return c.read_text(encoding="utf-8"), str(c.resolve())
        if store.exists(name):
            return store.read(name), f"template:{name}"
        raise SanstrError(f"no file or saved template named {name!r}")
    return load


def _template_source(arg: Optional[str], inline: Optional[str], store: TemplateStore) -> Tuple[str, str]:
    if inline is not None:
        return inline, "<inline>"
    if arg is None:
        raise SanstrError("no template given", hint="pass a file, a saved template name, '-' for stdin, or -e 'TEXT'")
    if arg == "-":
        return _read_input("-"), "<stdin>"
    p = Path(arg)
    if p.is_file():
        return p.read_text(encoding="utf-8"), str(p)
    name = arg[:-5] if arg.endswith(".tmpl") else arg
    if store.exists(name):
        return store.read(name), f"template:{name}"
    hint = did_you_mean(name, store.list())
    raise SanstrError(f"template {arg!r} is neither a file nor a saved template",
                      hint=hint or "list saved templates with: sanstr template list")


def _variables(args) -> Dict[str, Any]:
    data: Dict[str, Any] = load_declarations(args.declaration or [])
    for a in args.define or []:
        data.update(parse_assignment(a))
    return data


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_render(args, ui: UI) -> int:
    from .template import Template

    store = TemplateStore()
    src, name = _template_source(args.template, args.expr, store)
    t = Template(src, name, loader=_loader(store), strict=args.strict)
    for w in t.warnings:
        ui.warn(w)
    variables = _variables(args)
    ui.detail(f"variables: {', '.join(sorted(variables)) or '(none)'}")
    docs = t.render_documents(variables, filename=args.filename if args.output else None)
    if not args.strict and t.last_undefined:
        names = sorted(t.last_undefined)
        hints = [h for h in (did_you_mean(n, variables) for n in names) if h]
        ui.warn("undefined variable(s) left as-is: " + ", ".join(names)
                + (f" ({'; '.join(hints)})" if hints else "") + " — use --strict to make this an error")
    if not args.output:
        text = "\f".join(d for _, d in docs)
        if args.expr is not None and text and not text.endswith("\n"):
            text += "\n"           # like echo: inline templates are one-liners typed at a prompt
        _write_output(None, text)
        return 0
    out = Path(args.output)
    if len(docs) == 1 and args.filename is None:
        if args.dry_run:
            ui.info(f"would write {out} ({len(docs[0][1])} characters)")
            _write_output(None, docs[0][1])
        else:
            _write_output(str(out), docs[0][1])
            ui.info(f"wrote {out}")
        return 0
    for i, (fname, text) in enumerate(docs):
        target = out / (fname or f"output_{i + 1}.txt")
        if args.dry_run:
            ui.info(f"would write {target} ({len(text)} characters)")
        else:
            _write_output(str(target), text)
            ui.detail(f"wrote {target}")
    if not args.dry_run:
        ui.info(f"wrote {len(docs)} file(s) to {out}/")
    return 0


def _replacer(args):
    from .engines.replace import Replacer, load_rules, split_rule

    rules = [split_rule(r) for r in args.rules]
    for f in args.rules_file or []:
        rules += load_rules(f)
    if not rules:
        raise SanstrError("no rules given", hint="e.g. sanstr replace 'old->new' -i file.txt")
    return Replacer(rules, regex=args.regex, ignore_case=args.ignore_case, word=args.word,
                    preserve_case=args.preserve_case, engine=args.engine)


def cmd_replace(args, ui: UI) -> int:
    from .engines.batch import replace_paths

    rep = _replacer(args)
    ui.detail(f"engine: {rep.plan}")
    if args.input in (None, "-") or (Path(args.input).is_file() and not args.output and not args.in_place):
        text = _read_input(args.input)
        new, n = rep.sub(text)
        if args.diff or args.dry_run:
            from .strings import unified_diff
            name = args.input or "<stdin>"
            ui.diff("".join(unified_diff(text.splitlines(True), new.splitlines(True), f"a/{name}", f"b/{name}")))
            ui.info(f"{n} replacement(s)")
        elif args.output:
            _write_output(args.output, new)
            ui.info(f"{n} replacement(s) → {args.output}")
        else:
            _write_output(None, new)
            ui.detail(f"{n} replacement(s)")
        return 0
    in_place = args.in_place or (not args.output and (args.dry_run or args.diff))  # previews need no target
    report = replace_paths(
        rep, Path(args.input), Path(args.output) if args.output else None, in_place=in_place,
        dry_run=args.dry_run or args.diff, diff=args.diff, include=args.include or (), exclude=args.exclude or (),
        backup=args.backup, jobs=args.jobs, only_changed=args.only_changed, encoding=args.encoding,
    )
    verb = "would change" if (args.dry_run or args.diff) else "changed"
    for r in report.results:
        if r.diff:
            ui.diff(r.diff)
        if r.status == "changed":
            ui.detail(f"  {r.rel}: {r.replacements}")
        elif r.status == "binary":
            ui.detail(f"  {r.rel}: binary, skipped")
        elif r.status == "error":
            ui.error(f"{r.rel}: {r.error}")
    ui.info(f"{verb} {len(report.changed)} of {len(report.results)} file(s), "
            f"{report.replacements} replacement(s)" + (f", {len(report.errors)} error(s)" if report.errors else ""))
    return 1 if report.errors else 0


def cmd_rename(args, ui: UI) -> int:
    from .engines.rename import RenameRule, execute, make_plan
    from .engines.replace import split_rule

    find, target = split_rule(args.rule)
    rule = RenameRule(find, target, args.ignore_case)
    if args.prove:
        from .analysis.checks import rename_injectivity, solver_name
        r = rename_injectivity(find, target, args.ignore_case)
        ui.info(f"[{solver_name()}] {r.status}: {r.detail}")
    if args.input is None:
        raise SanstrError("rename needs --input", hint="e.g. sanstr rename '*.txt->*.md' -i docs/ --in-place")
    if args.dry_run and not args.in_place and not args.output:
        args.in_place = True            # a preview writes nothing, so the target does not matter
    out = None if args.in_place else (Path(args.output) if args.output else None)
    if out is None and not args.in_place:
        raise SanstrError("no output given", hint="pass --output DIR to copy renamed files, or --in-place")
    plan = make_plan(Path(args.input), rule, out, include=args.include or (), exclude=args.exclude or (),
                     force=args.force)
    for src, dst in plan.moves:
        (print if args.dry_run else ui.detail)(f"{src} → {dst}")
    if args.dry_run:
        ui.info(f"would rename {len(plan.moves)} file(s)" + ("" if plan.in_place else
                f" and copy {0 if args.only_matching else len(plan.untouched)} unchanged"))
        return 0
    execute(plan, only_matching=args.only_matching, force=args.force)
    ui.info(f"renamed {len(plan.moves)} file(s)" + ("" if plan.in_place else f" into {plan.out_root}/"))
    return 0


def cmd_escape(args, ui: UI, inverse: bool = False) -> int:
    text = _read_input(args.file or args.input)
    _write_output(args.output, unescape(text) if inverse else escape(text))
    return 0


def cmd_check(args, ui: UI) -> int:
    from .analysis.checks import solver_name, unreachable_branches
    from .template import Template
    from .template.filters import FILTERS
    from .template.lexer import VAR

    store = TemplateStore()
    src, name = _template_source(args.template, args.expr, store)
    t = Template(src, name, loader=_loader(store))
    problems = list(t.warnings)
    for kind, pos, spec, _ in t.tokens():
        if kind != VAR:
            continue
        for seg in spec.segs:
            if seg.filter is None:
                hint = did_you_mean(seg.ident, FILTERS)
                if hint and len(seg.ident) > 2:
                    line = src.count("\n", 0, pos) + 1
                    problems.append(f"{name}:{line}: '.{seg.ident}' is not a filter ({hint}); "
                                    f"it prints literally unless the value is a mapping with that key")
    if args.declaration or args.define:
        variables = _variables(args)
        t.render(variables)
        for n in sorted(t.last_undefined):
            hint = did_you_mean(n, variables)
            problems.append(f"{name}: undefined variable '{n}'" + (f" ({hint})" if hint else ""))
    for f in unreachable_branches(t, args.solver):
        problems.append(f"{name}:{f.line}: {f.message}")
    for p in problems:
        print(p)
    ui.info(("no problems found" if not problems else f"{len(problems)} problem(s)") + f" [solver: {solver_name()}]")
    return 1 if problems else 0


def cmd_vars(args, ui: UI) -> int:
    data = _variables(args)
    if args.json:
        print(json.dumps({k: list(v) if isinstance(v, range) else v for k, v in data.items()}, indent=2,
                         ensure_ascii=False, default=str))
        return 0
    from .template.values import to_text
    width = max((len(k) for k in data), default=0)
    for k, v in data.items():
        kind = type(v).__name__ if not isinstance(v, range) else "range"
        shown = to_text(v)
        if isinstance(v, str) and "\n" in v:
            kind = f"lines[{len([s for s in v.splitlines() if s.strip()])}]"
            shown = " | ".join(s.strip() for s in v.splitlines() if s.strip())
        if len(shown) > 70:
            shown = shown[:69] + "…"
        print(f"{k:<{width}}  {kind:<10} {shown}")
    return 0


def cmd_explain(args, ui: UI) -> int:
    what, items = args.what, args.items
    if what == "template":
        from .template import Template
        store = TemplateStore()
        src, name = _template_source(items[0] if items else None, args.expr, store)
        t = Template(src, name, loader=_loader(store))
        print("Tokens (regular layer):")
        from .template.lexer import KIND_NAMES
        for kind, pos, val, _ in t.tokens():
            shown = val.src if hasattr(val, "src") else val
            print(f"  {KIND_NAMES[kind]:<5} @{pos:<5} {shown!r}")
        print("\nParse tree (context-free layer):")
        print(t.dump())
        return 0
    if what == "glob":
        from .automata.fa import compare
        from .automata.glob import Glob
        if not items:
            raise SanstrError("explain glob needs a pattern")
        g = Glob(items[0], args.ignore_case)
        d = g.dfa()
        if args.dot:
            print(d.to_dot(items[0]))
            return 0
        print(f"glob     {g.pattern}")
        print(f"regex    {g.regex.pattern}")
        print(f"captures {g.ncaptures}")
        print(f"minimal DFA: {len(d)} states, {len(d.alphabet)} character classes")
        print(d.table())
        if args.vs:
            h = Glob(args.vs, args.ignore_case)
            rel = compare(g.ast(), h.ast())
            print(f"\ncompared with {args.vs!r}:")
            both, a_only, b_only = rel["both"], rel["only_first"], rel["only_second"]
            print("  overlap      : " + ("none — the patterns are disjoint" if both is None else f"e.g. {both!r}"))
            print(f"  only first   : " + ("none" if a_only is None else f"e.g. {a_only!r}"))
            print(f"  only second  : " + ("none" if b_only is None else f"e.g. {b_only!r}"))
            if a_only is None and b_only is None:
                print("  → the patterns are equivalent")
            elif a_only is None:
                print("  → the first pattern is contained in the second")
            elif b_only is None:
                print("  → the second pattern is contained in the first")
        return 0
    if what == "words":
        from .automata.aho import AhoCorasick, trie_regex
        if not items:
            raise SanstrError("explain words needs at least one word")
        print("Aho–Corasick automaton:")
        print(AhoCorasick(items).describe())
        print("\nTrie-compiled regex (executed in C):")
        print("  " + trie_regex(items))
        return 0
    if what == "rules":
        from .analysis.checks import rule_interactions
        from .engines.replace import Replacer, load_rules, split_rule
        rules = [split_rule(r) for r in items]
        for f in args.rules_file or []:
            rules += load_rules(f)
        rep = Replacer(rules, regex=args.regex, ignore_case=args.ignore_case)
        print(f"engine: {rep.plan}")
        if not args.regex:
            notes = rule_interactions(rules)
            for n in notes:
                print("note: " + n)
            if not notes:
                print("no interactions: applying the rules simultaneously or one by one gives the same result")
        return 0
    if what == "rename":
        from .analysis.checks import rename_injectivity, solver_name
        from .engines.replace import split_rule
        if not items:
            raise SanstrError("explain rename needs a rule like '*.txt->*.md'")
        find, target = split_rule(items[0])
        r = rename_injectivity(find, target, args.ignore_case)
        print(f"solver : {solver_name()}")
        print(f"result : {r.status}")
        print(f"detail : {r.detail}")
        return 0 if r.status in ("injective", "unknown") else 1
    if what == "expr":
        from .template.expr import parse_expr, to_source
        e = parse_expr(" ".join(items))
        print(to_source(e))
        print(repr(e))
        return 0
    raise SanstrError(f"cannot explain {what!r}", hint="choose template, glob, words, rules, rename or expr")


def cmd_filters(args, ui: UI) -> int:
    from .template.filters import aliases_of, catalogue
    for f in catalogue():
        al = aliases_of(f)
        doc = f.doc.splitlines()[0] if f.doc else ""
        print(f"{f.signature:<26} {doc}" + (f"  (alias: {', '.join(al)})" if al else ""))
    return 0


def cmd_diff(args, ui: UI) -> int:
    import re

    from .strings import diff as myers, edit_stats, unified_diff
    a, b = _read_input(args.a), _read_input(args.b)
    if args.words:
        ta, tb = re.findall(r"\s+|\w+|[^\w\s]", a), re.findall(r"\s+|\w+|[^\w\s]", b)
        out = []
        for op, i, j in myers(ta, tb):
            if op == "=":
                out.append(ta[i])
            elif op == "-":
                out.append(f"[-{ta[i]}-]")
            else:
                out.append(f"{{+{tb[j]}+}}")
        sys.stdout.write("".join(out))
        return 0 if ta == tb else 1
    al, bl = a.splitlines(keepends=True), b.splitlines(keepends=True)
    text = "".join(unified_diff(al, bl, args.a, args.b, context=args.context))
    ui.diff(text)
    ins, dels = edit_stats(myers(al, bl))
    ui.detail(f"{ins} insertion(s), {dels} deletion(s)")
    return 1 if text else 0


def cmd_template(args, ui: UI) -> int:
    store = TemplateStore()
    sub = args.tcmd
    if sub in (None, "list"):
        names = store.list()
        if not names:
            ui.info(f"no saved templates (they live in {store.dir})")
        for n in names:
            print(n)
        return 0
    if sub == "path":
        print(store.path(args.name) if args.name else store.dir)
        return 0
    name = args.name or _pick(store, sub)
    if name is None:
        return 1
    if sub == "show":
        sys.stdout.write(store.read(name))
    elif sub == "create":
        if args.source:
            content = _read_input(args.source)
        else:
            if sys.stdin.isatty():
                ui.info("Enter the template, then press Ctrl-D (Ctrl-Z Enter on Windows):")
            content = sys.stdin.read()
        p = store.save(name, content, overwrite=args.force)
        ui.info(f"saved template {name!r} → {p}")
    elif sub == "edit":
        store.edit(name)
    elif sub == "delete":
        store.path(name)
        if not args.yes:
            if not sys.stdin.isatty():
                raise SanstrError("refusing to delete without confirmation", hint="pass --yes")
            if input(f"Delete template {name!r}? [y/N] ").strip().lower() not in ("y", "yes"):
                ui.info("cancelled")
                return 1
        store.delete(name)
        ui.info(f"deleted template {name!r}")
    return 0


def _pick(store: TemplateStore, verb: str) -> Optional[str]:
    if verb == "create":
        raise SanstrError("template create needs a NAME", hint="sanstr template create NAME [--from FILE]")
    names = store.list()
    if not names:
        raise SanstrError("no saved templates")
    if not sys.stdin.isatty():
        raise SanstrError(f"template {verb} needs a NAME", hint=f"saved: {', '.join(names)}")
    for i, n in enumerate(names, 1):
        print(f"{i:>3}. {n}", file=sys.stderr)
    choice = input(f"Template to {verb} (number or name): ").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(names):
        return names[int(choice) - 1]
    if choice in names:
        return choice
    raise SanstrError(f"no such template: {choice!r}")


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

EPILOG = """\
examples:
  sanstr render greeting.tmpl -d people.txt            render a template
  sanstr render -e '{{ Hi $$name! }}' -D names=[Ada,Alan]
  sanstr replace 'colour->color' -i docs/ --in-place --diff
  sanstr replace -f rules.txt -i src/ -o out/ --word
  sanstr rename 'IMG_*.jpg->photo-*.jpg' -i photos/ --in-place --dry-run
  sanstr check greeting.tmpl -d people.txt             lint + dead-branch detection
  sanstr explain glob '*.{jpg,png}' --vs 'IMG_*'      show automata, compare patterns

legacy forms still work:  sanstr file.tmpl --declaration=vars.txt
                          sanstr 'old->new' --input=a.txt --output=b.txt [--mode=filename]
"""


def _common_decl(p: argparse.ArgumentParser) -> None:
    p.add_argument("-d", "--declaration", action="append", metavar="PATH",
                   help="declaration file or directory (repeatable; later files win)")
    p.add_argument("-D", "--define", action="append", metavar="NAME=VALUE", help="set one variable (repeatable)")


def _common_select(p: argparse.ArgumentParser) -> None:
    p.add_argument("--include", action="append", metavar="GLOB", help="only files matching GLOB (repeatable)")
    p.add_argument("--exclude", action="append", metavar="GLOB", help="skip files matching GLOB (repeatable)")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="sanstr", description="Templating, find/replace and renaming built on "
                                 "finite automata.", epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"sanstr {__version__}")
    g = ap.add_argument_group("global options")
    g.add_argument("-q", "--quiet", action="store_true", help="only print errors")
    g.add_argument("-v", "--verbose", action="store_true", help="explain what is happening")
    g.add_argument("--no-color", action="store_true", help="disable colours (also: NO_COLOR=1)")
    sub = ap.add_subparsers(dest="command", metavar="COMMAND")
    common = argparse.ArgumentParser(add_help=False)
    for flags, kw in ((("-q", "--quiet"), {"help": "only print errors"}),
                      (("-v", "--verbose"), {"help": "explain what is happening"}),
                      (("--no-color",), {"help": "disable colours"})):
        common.add_argument(*flags, action="store_true", default=argparse.SUPPRESS, **kw)

    def add(name: str, **kw):
        return sub.add_parser(name, parents=[common], **kw)

    p = add("render", help="render a template with variables")
    p.add_argument("template", nargs="?", help="template file, saved template name, or '-' for stdin")
    p.add_argument("-e", "--expr", metavar="TEXT", help="use TEXT as the template")
    _common_decl(p)
    p.add_argument("-o", "--output", metavar="PATH", help="output file, or directory for multi-file output")
    p.add_argument("--filename", metavar="TEMPLATE", help="name pattern for multi-file output, e.g. '$$env.conf'")
    p.add_argument("--strict", action="store_true", help="fail on undefined variables")
    p.add_argument("-n", "--dry-run", action="store_true", help="show what would be written")

    p = add("replace", help="find and replace in text, files or trees")
    p.add_argument("rules", nargs="*", metavar="RULE", help="'find->replace' (repeatable; applied simultaneously)")
    p.add_argument("-f", "--rules-file", action="append", metavar="FILE", help="file with one rule per line")
    p.add_argument("-i", "--input", metavar="PATH", help="file or directory ('-' or omitted: stdin)")
    p.add_argument("-o", "--output", metavar="PATH", help="output file or directory")
    p.add_argument("--in-place", action="store_true", help="edit files where they are (atomic)")
    p.add_argument("--backup", metavar="SUFFIX", help="with --in-place, keep originals as FILE+SUFFIX")
    p.add_argument("-r", "--regex", action="store_true", help="rules are Python regular expressions")
    p.add_argument("-I", "--ignore-case", action="store_true", help="case-insensitive matching")
    p.add_argument("-w", "--word", action="store_true", help="match whole words only")
    p.add_argument("-p", "--preserve-case", action="store_true", help="Foo→Bar, FOO→BAR, foo→bar")
    _common_select(p)
    p.add_argument("-n", "--dry-run", action="store_true", help="report without writing")
    p.add_argument("--diff", action="store_true", help="show a unified diff (implies --dry-run)")
    p.add_argument("--only-changed", action="store_true", help="with -o DIR, write only files that changed")
    p.add_argument("-j", "--jobs", type=int, default=1, metavar="N", help="parallel processes (0 = all CPUs)")
    p.add_argument("--engine", default="auto", choices=("auto", "builtin", "trie", "regex", "aho", "kmp", "horspool"),
                   help="matching engine (default: chosen automatically)")
    p.add_argument("--encoding", default="utf-8", help="text encoding (default utf-8)")

    p = add("rename", help="rename or copy files using glob captures")
    p.add_argument("rule", metavar="RULE", help="'pattern->target', e.g. '*.txt->*.md' or 'IMG_*->{1}'")
    p.add_argument("-i", "--input", metavar="PATH", help="file or directory")
    p.add_argument("-o", "--output", metavar="DIR", help="copy renamed files into DIR")
    p.add_argument("--in-place", action="store_true", help="rename where they are")
    p.add_argument("-I", "--ignore-case", action="store_true")
    _common_select(p)
    p.add_argument("--only-matching", action="store_true", help="with -o, copy only renamed files")
    p.add_argument("--force", action="store_true", help="allow overwriting existing files")
    p.add_argument("--prove", action="store_true", help="use the SMT solver to check the rule can never collide")
    p.add_argument("-n", "--dry-run", action="store_true", help="print the plan only")

    for name, helptext in (("escape", "escape reserved sequences so text renders literally"),
                           ("unescape", "undo escape")):
        p = add(name, help=helptext)
        p.add_argument("file", nargs="?", help="input file (default stdin)")
        p.add_argument("--input", help=argparse.SUPPRESS)
        p.add_argument("-o", "--output", help="output file (default stdout)")

    p = add("check", help="lint a template: syntax, undefined variables, dead branches")
    p.add_argument("template", nargs="?")
    p.add_argument("-e", "--expr", metavar="TEXT")
    _common_decl(p)
    p.add_argument("--solver", choices=("z3", "dpll"), help="force a solver (default: z3 if installed)")

    p = add("vars", help="show the variables a declaration file defines")
    _common_decl(p)
    p.add_argument("paths", nargs="*", help="declaration files (same as -d)")
    p.add_argument("--json", action="store_true")

    p = add("explain", help="show the automata behind templates, globs, word sets and rules")
    p.add_argument("what", choices=("template", "glob", "words", "rules", "rename", "expr"))
    p.add_argument("items", nargs="*")
    p.add_argument("-e", "--expr", metavar="TEXT", help="inline template (explain template)")
    p.add_argument("--vs", metavar="GLOB", help="compare with a second glob")
    p.add_argument("--dot", action="store_true", help="print the DFA as Graphviz DOT")
    p.add_argument("-I", "--ignore-case", action="store_true")
    p.add_argument("-r", "--regex", action="store_true")
    p.add_argument("-f", "--rules-file", action="append", metavar="FILE", help="rules file (explain rules)")

    add("filters", help="list template filters")

    p = add("diff", help="LCS-based diff of two files (Myers' algorithm)")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--words", action="store_true", help="word-level diff")
    p.add_argument("-U", "--context", type=int, default=3)

    p = add("template", help="manage saved templates")
    p.add_argument("tcmd", nargs="?", choices=("list", "show", "create", "edit", "delete", "path"))
    p.add_argument("name", nargs="?")
    p.add_argument("--from", dest="source", metavar="FILE", help="create: read content from FILE")
    p.add_argument("--force", action="store_true", help="create: overwrite")
    p.add_argument("-y", "--yes", action="store_true", help="delete: do not ask")

    add("version", help="print the version")
    return ap


def _legacy(argv: List[str]) -> List[str]:
    """Translate the 1.x calling conventions into subcommands."""
    if not argv:
        return argv
    i = 0
    while i < len(argv) and argv[i] in ("-q", "--quiet", "-v", "--verbose", "--no-color"):
        i += 1
    if i >= len(argv):
        return argv
    head, rest, pre = argv[i], argv[i + 1 :], argv[:i]
    if head == "process":
        if not rest:
            return pre + ["render"]
        head, rest = rest[0], rest[1:]
    elif head in COMMANDS or head.startswith("-"):
        return argv
    mode = "content"
    out: List[str] = []
    for a in rest:
        if a.startswith("--mode="):
            mode = a.split("=", 1)[1]
        elif a == "--mode":
            mode = "__next__"
        elif mode == "__next__":
            mode = a
        else:
            out.append(a)
    from .engines.replace import split_rule
    is_rule = False
    if not Path(head).exists():
        try:
            split_rule(head)
            is_rule = True
        except SanstrError:
            pass
    if is_rule:
        return pre + (["rename"] if mode == "filename" else ["replace"]) + [head] + out
    return pre + ["render", head] + out


def main(argv: Optional[Sequence[str]] = None) -> int:
    args_in = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args_in = _legacy(args_in)
        args = parser.parse_args(args_in)
    except SanstrError as e:
        UI().error(str(e))
        return 2
    ui = UI(args.quiet, args.verbose, False if args.no_color else None)
    if args.command is None:
        parser.print_help()
        return 2
    if args.command == "vars" and args.paths:
        args.declaration = (args.declaration or []) + args.paths
    handlers = {
        "render": cmd_render, "replace": cmd_replace, "rename": cmd_rename,
        "escape": lambda a, u: cmd_escape(a, u, False), "unescape": lambda a, u: cmd_escape(a, u, True),
        "check": cmd_check, "vars": cmd_vars, "explain": cmd_explain, "filters": cmd_filters,
        "diff": cmd_diff, "template": cmd_template,
        "version": lambda a, u: print(f"sanstr {__version__}") or 0,
    }
    try:
        return handlers[args.command](args, ui)
    except SanstrError as e:
        ui.error(str(e))
        return 1
    except KeyboardInterrupt:
        ui.error("interrupted")
        return 130
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except Exception:
            pass
        return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
