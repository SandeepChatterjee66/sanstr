import subprocess
import sys

import pytest

from sanstr.cli import _legacy, main


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SANSTR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SANSTRRC", str(tmp_path / "rc"))
    monkeypatch.setenv("NO_COLOR", "1")


def run(capsys, *argv):
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_legacy_translation(tmp_path):
    assert _legacy(["t.tmpl", "--declaration=d"]) == ["render", "t.tmpl", "--declaration=d"]
    assert _legacy(["a->b", "--input=x", "--output=y"]) == ["replace", "a->b", "--input=x", "--output=y"]
    assert _legacy(["*.a->*.b", "--input", "x", "--mode", "filename"]) == ["rename", "*.a->*.b", "--input", "x"]
    assert _legacy(["process", "t.tmpl"]) == ["render", "t.tmpl"]
    assert _legacy(["-v", "replace", "a->b"]) == ["-v", "replace", "a->b"]


def test_render(tmp_path, capsys):
    (tmp_path / "people.txt").write_text("names = ''''\nAda\nAlan\n'''\ngreeting = \"Hi\"\n")
    (tmp_path / "t.tmpl").write_text("{{ $$greeting $$name! }}\n")
    code, out, err = run(capsys, str(tmp_path / "t.tmpl"), f"--declaration={tmp_path / 'people.txt'}")
    assert code == 0 and out == "Hi Ada!\nHi Alan!\n"
    code, out, _ = run(capsys, "render", "-e", "$$x.upper", "-D", "x=yo")
    assert out == "YO\n"


def test_render_multi_file(tmp_path, capsys):
    out = tmp_path / "out"
    code, _, err = run(capsys, "render", "-e", "{{ [$$env] }}\\f", "-D", "envs=[dev,prod]", "-o", str(out),
                       "--filename", "$$env.ini")
    assert code == 0 and sorted(p.name for p in out.iterdir()) == ["dev.ini", "prod.ini"]
    assert (out / "prod.ini").read_text() == "[prod]"


def test_render_warnings_and_strict(capsys):
    code, out, err = run(capsys, "render", "-e", "hi $$nmae", "-D", "name=x")
    assert code == 0 and "did you mean 'name'" in err
    code, _, err = run(capsys, "render", "-e", "hi $$nmae", "-D", "name=x", "--strict")
    assert code == 1 and "undefined variable" in err


def test_replace_file_stdout_and_inplace(tmp_path, capsys):
    f = tmp_path / "f.txt"
    f.write_text("colour flavour")
    code, out, _ = run(capsys, "replace", "colour->color", "flavour->flavor", "-i", str(f))
    assert out == "color flavor" and f.read_text() == "colour flavour"
    code, out, err = run(capsys, "replace", "colour->color", "-i", str(f), "--in-place")
    assert code == 0 and f.read_text() == "color flavour" and "1 replacement" in err


def test_replace_tree_diff(tmp_path, capsys):
    (tmp_path / "a.txt").write_text("x\nold\n")
    code, out, err = run(capsys, "replace", "old->new", "-i", str(tmp_path), "--in-place", "--diff")
    assert "-old\n+new\n" in out and "would change 1 of 1" in err
    assert (tmp_path / "a.txt").read_text() == "x\nold\n"


def test_rename(tmp_path, capsys):
    for n in ("IMG_1.jpg", "IMG_2.jpg"):
        (tmp_path / n).write_text(n)
    code, out, _ = run(capsys, "rename", "IMG_*.jpg->photo-*.jpg", "-i", str(tmp_path), "--in-place", "-n")
    assert "IMG_1.jpg → photo-1.jpg" in out
    code, _, _ = run(capsys, "rename", "IMG_*.jpg->photo-*.jpg", "-i", str(tmp_path), "--in-place")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["photo-1.jpg", "photo-2.jpg"]
    code, _, err = run(capsys, "rename", "photo-*.jpg->x.jpg", "-i", str(tmp_path), "--in-place")
    assert code == 1 and "two files would be renamed" in err


def test_escape_roundtrip(tmp_path, capsys):
    f = tmp_path / "raw.txt"
    f.write_text("cost: $$5 {{x}} a->b")
    code, esc, _ = run(capsys, "escape", str(f))
    (tmp_path / "e.txt").write_text(esc)
    code, back, _ = run(capsys, "unescape", str(tmp_path / "e.txt"))
    assert back == f.read_text()
    code, rendered, _ = run(capsys, "render", str(tmp_path / "e.txt"))
    assert rendered == f.read_text()


def test_check(tmp_path, capsys):
    t = tmp_path / "t.tmpl"
    t.write_text("{{ IF $$x }}a{{ ELIF $$x }}b{{ ENDIF }} $$name.uppr\n")
    code, out, err = run(capsys, "check", str(t), "-D", "nam=1")
    assert code == 1
    assert "never reached" in out and "'.uppr' is not a filter" in out and "undefined variable 'name'" in out


def test_explain_and_misc(capsys):
    code, out, _ = run(capsys, "explain", "glob", "*.txt", "--vs", "*.md")
    assert "minimal DFA" in out and "disjoint" in out
    code, out, _ = run(capsys, "explain", "words", "he", "she", "hers")
    assert "Aho–Corasick" in out
    code, out, _ = run(capsys, "explain", "template", "-e", "{{ $$a }}")
    assert "Block" in out
    code, out, _ = run(capsys, "filters")
    assert "slice[start:end:step]" in out
    code, out, _ = run(capsys, "vars", "-D", "x=1...3")
    assert "range" in out


def test_template_store(tmp_path, capsys):
    src = tmp_path / "g.tmpl"
    src.write_text("Hello $$who")
    assert run(capsys, "template", "create", "greet", "--from", str(src))[0] == 0
    assert run(capsys, "template", "list")[1] == "greet\n"
    assert run(capsys, "render", "greet", "-D", "who=me")[1] == "Hello me"
    code, _, err = run(capsys, "render", "gret")
    assert code == 1 and "did you mean 'greet'" in err
    assert run(capsys, "template", "delete", "greet", "--yes")[0] == 0
    assert run(capsys, "template", "list")[1] == ""
    code, _, err = run(capsys, "template", "create", "../evil", "--from", str(src))
    assert code == 1 and "invalid template name" in err


def test_diff_command(tmp_path, capsys):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("one two three\n")
    b.write_text("one 2 three\n")
    code, out, _ = run(capsys, "diff", str(a), str(b), "--words")
    assert code == 1 and out == "one [-two-]{+2+} three\n"


def test_module_entrypoint():
    r = subprocess.run([sys.executable, "-m", "sanstr", "version"], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.startswith("sanstr 2.")


def test_usage_error_exit_code(capsys):
    with pytest.raises(SystemExit) as e:
        main(["replace", "--engine", "nope"])
    assert e.value.code == 2


def test_previews_need_no_output(tmp_path, capsys):
    d = tmp_path / "d"
    d.mkdir()
    (d / "a.txt").write_text("colour\n")
    (d / "IMG_1.jpg").write_text("")
    code, out, _ = run(capsys, "replace", "colour->color", "-i", str(d), "--diff")
    assert code == 0 and "+color" in out and (d / "a.txt").read_text() == "colour\n"
    code, out, err = run(capsys, "rename", "IMG_*.jpg->p-*.jpg", "-i", str(d), "-n")
    assert code == 0 and "p-1.jpg" in out + err
    assert (d / "IMG_1.jpg").exists()


def test_explain_rules_file(tmp_path, capsys):
    (tmp_path / "r.txt").write_text("# c\ncat->dog\ncategory->kind\n")
    code, out, _ = run(capsys, "explain", "rules", "-f", str(tmp_path / "r.txt"))
    assert code == 0 and "2 literal(s)" in out and "occurs inside" in out
