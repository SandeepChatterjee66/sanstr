import json

import pytest

from sanstr.declarations import load, parse_assignment, parse_declarations
from sanstr.errors import DeclarationError

SAMPLE = """
# comment
// also a comment
name = "John \\"JD\\" Doe"
raw = 'C:\\temp'
title = ''' Software Engineer '''
age = 30   # inline comment
height = 5.9
admin = true
colors = [red, "light, blue", 3]
names = ''''
Alice
Bob
Charlie
'''
quotes = \"\"\"
line "one"
\"\"\"
numbers = 1...5
down = 3...1
padded = 01...12 step 4
letters = a...e
dates = 2024-01-30...2024-02-02
weekly = 2024-01-01...2024-01-22 step 7
url = http://example.com/a#b
"""


def test_all_forms():
    v = parse_declarations(SAMPLE)
    assert v["name"] == 'John "JD" Doe'
    assert v["raw"] == "C:\\temp"
    assert v["title"] == " Software Engineer "
    assert v["age"] == 30 and v["height"] == 5.9 and v["admin"] is True
    assert v["colors"] == ["red", "light, blue", 3]
    assert v["names"] == "Alice\nBob\nCharlie"
    assert v["quotes"] == 'line "one"'
    assert list(v["numbers"]) == [1, 2, 3, 4, 5]
    assert list(v["down"]) == [3, 2, 1]
    assert v["padded"] == ["01", "05", "09"]
    assert v["letters"] == list("abcde")
    assert v["dates"] == ["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02"]
    assert v["weekly"] == ["2024-01-01", "2024-01-08", "2024-01-15", "2024-01-22"]
    assert v["url"] == "http://example.com/a#b"  # '#' without preceding space is not a comment


def test_closing_on_content_line():
    assert parse_declarations("xs = ''''\na\nb'''\n")["xs"] == "a\nb"


@pytest.mark.parametrize("text,line,fragment", [
    ("a = 1\nnot a declaration\n", 2, "expected 'name = value'"),
    ("1bad = 2\n", 1, "expected 'name = value'"),
    ("x = ''''\nnever closed\n", 1, "unterminated multi-line"),
    ('x = "open\n', 1, "unterminated double-quoted"),
    ("x = 5...abc\n", 1, "cannot make a range"),
    ("x = 1...5 step 0\n", 1, "step cannot be 0"),
    ("x = 1...5 step -1\n", 1, "never reaches"),
])
def test_errors_have_locations(text, line, fragment):
    with pytest.raises(DeclarationError) as e:
        parse_declarations(text, "f.txt")
    assert e.value.line == line
    assert fragment in str(e.value)
    assert str(e.value).startswith(f"f.txt:{line}")


def test_load_dir_and_json(tmp_path):
    (tmp_path / "a.txt").write_text("x = 1\ny = 2\n")
    (tmp_path / "b.json").write_text(json.dumps({"y": 3, "user": {"name": "Ada"}}))
    (tmp_path / ".hidden").write_text("this is not parsed")
    v = load([tmp_path])
    assert v == {"x": 1, "y": 3, "user": {"name": "Ada"}}


def test_assignment():
    assert parse_assignment("names=[a,b]") == {"names": ["a", "b"]}
    with pytest.raises(DeclarationError):
        parse_assignment("novalue")


def test_huge_ranges_are_lazy():
    v = parse_declarations("n = 1...4000000\n")["n"]
    assert isinstance(v, range) and len(v) == 4_000_000
