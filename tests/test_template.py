import random

import pytest

from sanstr import Template, escape, render, unescape
from sanstr.errors import PlanError, RenderError, TemplateSyntaxError


class TestReferences:
    def test_basic(self):
        assert render("Hello $$name, you are $$age.", name="John", age=30) == "Hello John, you are 30."

    @pytest.mark.parametrize("tpl,expected", [
        ("$$n.upper", "JOHN DOE"), ("$$n.title", "John Doe"), ("$$n.camel", "johnDoe"),
        ("$$n.pascal", "JohnDoe"), ("$$n.snake", "john_doe"), ("$$n.kebab", "john-doe"),
        ("$$n.constant", "JOHN_DOE"), ("$$n.len", "8"), ("$$n.length", "8"),
        ("$$n.upper.slice[0:3]", "JOH"), ("$$n | upper | slice[-3:]", "DOE"),
        ("$$n.lower | slice[1:4]", "ohn"), ("$$n.replace[o->0]", "j0hn d0e"),
        ("$$n.regex[(\\w+) ]", "john"), ("$$n.regex[[a-z]+$]", "doe"),
        ("$$n.slug", "john-doe"), ("$$n.reverse", "eod nhoj"), ("$${n}.upper", "john doe.upper"),
        ("$${ n | upper }", "JOHN DOE"), ("$$n.truncate[5]", "john…"), ("$$n.center[12].len", "12"),
    ])
    def test_filters(self, tpl, expected):
        assert render(tpl, n="john doe") == expected

    def test_unknown_segments_stay_literal(self):
        assert render("$$file.txt / $$host.example.com", file="a", host="web") == "a.txt / web.example.com"
        assert render("Hi $$name.", name="Ann") == "Hi Ann."

    def test_mappings(self):
        assert render("$$user.name.upper $$user.title", user={"name": "ada", "title": "Dr"}) == "ADA Dr"

    def test_arithmetic(self):
        v = {"age": 25, "year": "2024", "date": "2024-01-15", "port": 8000, "env": "prod", "app": "web"}
        assert render("$$age+5 $$year+1 $$year-1 $$date+30 $$date-15", v) == "30 2025 2023 2024-02-14 2023-12-31"
        assert render("$$port+$$env.len", v) == "8004"
        assert render("$$app-$$env", v) == "web-prod"      # '-$$' is never subtraction
        assert render("$$app+1", v) == "web+1"             # non-numeric: literal
        assert render("$${age}-5", v) == "25-5"            # braces end the reference

    def test_lists_and_split(self):
        assert render("$$xs", xs=["a", "b"]) == "a, b"
        assert render("$$xs.join[ | ]", xs=["a", "b"]) == "a | b"
        assert render("$$xs.upper.join[-]", xs=["a", "b"]) == "A-B"
        assert render("$$s[[,]].count", s="a,b,,c") == "3"
        assert render("$$xs.sort.join[,]", xs=[10, 9, 100]) == "9,10,100"

    def test_undefined(self):
        t = Template("[$$nope] [$$nope.upper] [$$ENV.SANSTR_NOPE | default[x]]")
        assert t.render() == "[$$nope] [$$nope.upper] [x]"
        assert t.last_undefined == {"nope": 2}
        with pytest.raises(RenderError) as e:
            Template("hi $$nmae").render({"name": 1}, strict=True)
        assert "did you mean 'name'" in str(e.value)
        assert e.value.line == 1 and e.value.col == 4

    def test_specials(self):
        out = render("$$TODAY|$$ENV.SANSTR_T|$$PWD", )
        today, env, pwd = out.split("|")
        assert len(today) == 10 and env == "$$ENV.SANSTR_T" and pwd


class TestBlocks:
    def test_implicit_iteration(self):
        assert render("{{ Hello $$name! }}", names="Alice\nBob\n\nCharlie ") == "Hello Alice!\nHello Bob!\nHello Charlie!"
        assert render("{{ $$city }}", cities=["a", "b"]) == "a\nb"
        assert render("{{ $$person }}", people=["x"]) == "x"

    def test_separators(self):
        v = {"xs": [1, 2, 3]}
        assert render("{{ $$x }}\\t", v) == "1\t2\t3"
        assert render("{{ $$x }}\\s", v) == "1 2 3"
        assert render("{{ $$x }}\\0", v) == "123"
        assert render("{{ $$x }}[[, ]].", v) == "1, 2, 3."
        assert render("{{ $$x }}\\n!", v) == "1\n2\n3!"

    def test_lockstep_and_nesting(self):
        assert render("{{ $$n=$$e }}[[;]]", ns=["a", "b"], es=[1, 2]) == "a=1;b=2"
        assert render("{{ $$x{{ $$y }}[[]] }}[[ ]]", xs="12", ys=["a", "b"], ) == "12ab"
        assert render("{{ $$x:{{ $$y }}[[,]] }}[[ ]]", xs=[1, 2], ys=["a", "b"]) == "1:a,b 2:a,b"
        with pytest.raises(RenderError, match="together"):
            render("{{ $$n $$e }}", ns=[1, 2], es=[1])

    def test_split_directive(self):
        assert render("{{ $$items[[,]]- $$item }}", items="a, b,c") == "- a\n- b\n- c"
        assert render("{{ $$chars[[]]<$$char> }}\\0", chars="abc") == "<a><b><c>"

    def test_explicit_definition_wins(self):
        assert render("{{ $$name }}", name="Solo", names=["a", "b"]) == "Solo"

    def test_loop_info(self):
        assert render("{{ $$loop.index/$$loop.length $$x }}[[, ]]", xs="a\nb") == "1/2 a, 2/2 b"

    def test_multiline_body(self):
        tpl = "{{ $$greeting $$name!\nYou are in $$dept. }}\n"
        out = render(tpl, greeting="Welcome", names=["Ann", "Bob"], dept="R&D")
        assert out == "Welcome Ann!\nYou are in R&D.\nWelcome Bob!\nYou are in R&D.\n"


class TestControl:
    def test_if(self):
        assert render("{{ IF $$age > 18 }}Adult{{ ENDIF }}", age=25) == "Adult"
        assert render("{{ IF $$age > 18 }}Adult{{ ENDIF }}", age="9") == ""
        t = '{{ IF $$role == "admin" }}A{{ ELIF $$role in ["x"] }}X{{ ELSE }}U{{ ENDIF }}'
        assert render(t.replace('in ["x"]', 'startswith "e"'), role="admin") == "A"
        assert render(t.replace('in ["x"]', 'startswith "e"'), role="editor") == "X"
        assert render(t.replace('in ["x"]', 'startswith "e"'), role="viewer") == "U"

    @pytest.mark.parametrize("cond,expected", [
        ("$$a and $$b", False), ("$$a or $$b", True), ("not $$b", True), ("!$$b && $$a", True),
        ("$$n >= 10", True), ("$$n < 9.5", False), ('$$s contains "ell"', True), ('"ell" in $$s', True),
        ('$$s matches "^h.l+o$"', True), ('$$s endswith "lo"', True), ("$$n in 1...10", True),
        ("$$xs contains 2", True), ("3 not in $$xs", True), ("($$a or $$b) and not ($$n == 10)", False),
        ('$$missing == ""', True), ("$$flag", False), ("$$flag == false", True), ('$$a == "true"', True),
    ])
    def test_expressions(self, cond, expected):
        v = {"a": True, "b": False, "n": 10, "s": "hello", "xs": [1, 2], "flag": "no"}
        assert render("{{ IF " + cond + " }}T{{ ELSE }}F{{ ENDIF }}", v) == ("T" if expected else "F")

    def test_no_eval(self):
        with pytest.raises(TemplateSyntaxError):
            render('{{ IF __import__("os").system("echo pwned") }}x{{ ENDIF }}')

    def test_for_and_standalone_lines(self):
        tpl = "list:\n{{ FOR p IN people }}\n  - $$p.upper\n{{ ENDFOR }}\nend\n"
        assert render(tpl, people=["a", "b"]) == "list:\n  - A\n  - B\nend\n"
        assert render('{{ FOR i IN 1...3 SEP ", " }}$$i{{ ENDFOR }}') == "1, 2, 3"
        assert render("{{ FOR c IN $$s[[,]] SEP \"+\" }}$$c{{ ENDFOR }}", s="x,y") == "x+y"

    def test_for_inside_block_does_not_double_iterate(self):
        assert render("{{ {{ FOR c IN cs SEP \",\" }}$$c{{ ENDFOR }} }}", cs=["a", "b"]) == "a,b"

    def test_set_and_comments(self):
        tpl = "{{# a comment #}}\n{{ SET who = $$name.upper }}\nhi $$who\n"
        assert render(tpl, name="ann") == "hi ANN\n"

    def test_nested_if_in_block(self):
        tpl = '{{ [$$env]\ndebug = {{ IF $$env == "dev" }}true{{ ELSE }}false{{ ENDIF }} }}\\n\n'
        assert render(tpl, envs=["dev", "prod"]) == "[dev]\ndebug = true\n[prod]\ndebug = false\n"


class TestErrors:
    @pytest.mark.parametrize("tpl,fragment,line", [
        ("a\n{{ $$x", "never closed", 2),
        ("{{ IF $$x }}y", "IF opened here is never closed", 1),
        ("x\n{{ ENDIF }}", "ENDIF without IF", 2),
        ("{{ IF $$a }}{{ ELSE }}{{ ELSE }}{{ ENDIF }}", "second ELSE", 1),
        ("{{ IF $$a == }}x{{ ENDIF }}", "ended early", 1),
        ("{{ IF admin }}x{{ ENDIF }}", "unknown name 'admin'", 1),
        ("{{ FOR x }}{{ ENDFOR }}", "malformed FOR", 1),
        ("$$x.slice[a:b]", "integers", 1),
        ("$$x.regex[(]", "invalid regular expression", 1),
        ("{{ IF $$a }}\n}}\n{{ ENDIF }}", "is open", 2),
    ])
    def test_syntax_errors(self, tpl, fragment, line):
        with pytest.raises(TemplateSyntaxError) as e:
            Template(tpl)
        assert fragment in str(e.value)
        assert e.value.line == line

    def test_stray_close_is_text_with_warning(self):
        t = Template("a }} b")
        assert t.render() == "a }} b"
        assert t.warnings and "without a matching" in t.warnings[0]

    def test_include(self, tmp_path):
        files = {"main": "A {{ INCLUDE \"part\" }} C", "part": "B=$$x", "loop1": "{{ INCLUDE \"loop2\" }}",
                 "loop2": "{{ INCLUDE \"loop1\" }}"}
        loader = lambda name, frm: (files[name], name)  # noqa: E731
        assert Template(files["main"], "main", loader=loader).render(x=1) == "A B=1 C"
        with pytest.raises(TemplateSyntaxError, match="include cycle"):
            Template(files["loop1"], "loop1", loader=loader)


class TestEscape:
    ALPHA = ["\\", "{", "}", "$", "[", "]", "-", ">", "|", "a", "\n", " "]

    def test_roundtrip_fuzz(self):
        rng = random.Random(11)
        for _ in range(5000):
            s = "".join(rng.choice(self.ALPHA) for _ in range(rng.randint(0, 14)))
            e = escape(s)
            assert unescape(e) == s, s
            assert render(e) == s, (s, e)

    def test_windows_paths_untouched(self):
        assert escape("C:\\Users\\me") == "C:\\Users\\me"
        assert escape("a $$b {{c}}") == "a \\$$b \\{{c\\}}"


class TestDocuments:
    def test_documents_named_by_scope(self):
        t = Template("{{ [$$env]\nport=$$loop.index }}\\f")
        docs = t.render_documents({"envs": ["dev", "prod"]}, filename="$$env.ini")
        assert docs == [("dev.ini", "[dev]\nport=1"), ("prod.ini", "[prod]\nport=2")]

    def test_unsafe_and_duplicate_names(self):
        t = Template("{{ $$e }}\\f")
        with pytest.raises(PlanError):
            t.render_documents({"es": ["a"]}, filename="../$$e")
        with pytest.raises(PlanError):
            t.render_documents({"es": ["a", "b"]}, filename="same.txt")


def test_dump_and_references():
    t = Template("{{ $$a {{ IF $$b }}$$c{{ ENDIF }} }}")
    assert t.references() == ["a", "b", "c"]
    assert "Block" in t.dump() and "IF $$b" in t.dump()


def test_filter_rules_keep_spaces():
    assert render("$$e.replace[.-> ].title", e="john.doe") == "John Doe"


def test_documents_trailing_form_feed():
    docs = Template(r"{{ $$env }}\f").render_documents(envs=["dev", "prod"], filename="$$env.conf")
    assert docs == [("dev.conf", "dev"), ("prod.conf", "prod")]
