import re

import pytest

from v_edit.app import App
from v_edit.keys import Decoder, Paste, encode

TOKEN = re.compile(r"(?:C-M-|[CMS]-)*<\w+>|C-M-.|[CM]-.|.", re.S)


def app_with(text, mode):
    app = App(mode=mode)
    app.buf.lines = text.split("\n")
    return app


def press(app, keys):
    """Keys separated as in "dw", "C-x C-s" (use <spc> for a space)."""
    for part in keys.split(" "):
        for k in TOKEN.findall(part):
            app.handle(" " if k == "<spc>" else k)
    return app


def text(app):
    return "\n".join(app.buf.lines)


@pytest.mark.parametrize("before,keys,after", [
    ("foo bar baz", "dw", "bar baz"),
    ("foo bar baz", "2dw", "baz"),
    ("foo bar baz", "wcwX<esc>", "foo X baz"),
    ("foo\nbar", "dw", "\nbar"),
    ("a b\n  c", "wdw", "a \n  c"),
    ("a\nb\nc", "dd", "b\nc"),
    ("a\nb\nc", "2ddp", "c\na\nb"),
    ("a\nb\nc", "Gdd", "a\nb"),
    ("a\nb\nc", "dG", ""),
    ("a\nb\nc", "jdgg", "c"),
    ("a\nb", "yyjp", "a\nb\na"),
    ("a\nb", "jyyggP", "b\na\nb"),
    ("abc", "xp", "bac"),
    ("abc", "3ixy<esc>", "xyxyxyabc"),
    ("a", "2ohi<esc>", "a\nhi\nhi"),
    ("a b c d", "dw..", "d"),
    ("a\nb\nc", "A!<esc>j.j.", "a!\nb!\nc!"),
    ("f(a, b)", "fadi(", "f()"),
    ("f(a, b)", "fada(", "f"),
    ("x{\n1\n2\n}", "jdi{", "x{\n}"),
    ('s = "hi there"', 'ci"yo<esc>', 's = "yo"'),
    ("foo bar baz", "wdaw", "foo baz"),
    ("foo bar", "wdaw", "foo"),
    ("foo.bar", "diw", ".bar"),
    ("abcdef", "lvld", "adef"),
    ("a\nb\nc", "Vjd", "c"),
    ("a b c", "dt<spc>", " b c"),
    ("a,b,c", "dt,", ",b,c"),
    ("a,b,c", "d2f,", "c"),
    ("a\nb\nc", "J", "a b\nc"),
    ("abc", "~~", "ABc"),
    ("abc def", "gUiw", "ABC def"),
    ("abc", "rx", "xbc"),
    ("abc", "xxu", "bc"),
    ("abc", "xxuuC-r", "bc"),
    ("a1\na2\na3", "qaxjqj", "1\n2\na3".replace("2", "a2")),
    ("a1\na2\na3", "qaxjq2@a", "1\n2\n3"),
    ("a1\na2\na3", "qaxjq9@a", "1\n2\n3"),
    ("foo foo\nfoo", ":%s/foo/x/g<enter>", "x x\nx"),
    ("foo foo\nfoo", ":s/foo/x/<enter>", "x foo\nfoo"),
    ("ab", r":s/\(a\)\(b\)/\2\1/<enter>", "ba"),
    ("a+b", ":s/+/-/<enter>", "a-b"),
    ("a,b,c", r":s/,/\r/g<enter>", "a\nb\nc"),
    ("a\nb\nc\nd", ":2,3d<enter>", "a\nd"),
    ("a\nb\nc", ":1m2<enter>", "b\na\nc"),
    ("a\nb\nc", ":3t0<enter>", "c\na\nb\nc"),
    ("a\nb\nc", "Vj:norm<spc>A;<enter>", "a;\nb;\nc"),
    ("xx b\nb", "/b<enter>x", "xx \nb"),
    ("one two one", "*x", "one two ne"),
    ("a b c", "d/c<enter>", "c"),
    ("a\n\nb\n\nc", "d}", "\nb\n\nc"),
    ("a", '"ayy"bP', "a"),
    ("ab\ncd", '"ayyjyy"ap', "ab\ncd\nab"),
    ("foo bar", "yiwwviwp", "foo foo"),
    ("\tx", ">>", "\t\tx"),
    ("  a\nb", "A<enter>c<esc>", "  a\n  c\nb"),
    ("abc", "5l", "abc"),
    ("abc", "$C-hx", "ac"),
    ("(a (b) c)", "%x", "(a (b) c"),
    ("a b", "wmajd`a", "a b"),
    ("ab\ncd\nef", "lddx", "c\nef"),         # neovim keeps the column
    ("a\n\nb", "jvd", "a\nb"),
    ("a b\nc", "Viwd", " b\nc"),
    ("ab", "db", "ab"),
    ("foo bar", "yiwwviwpx", "foo fo"),
])
def test_neovim(before, keys, after):
    assert text(press(app_with(before, "neovim"), keys)) == after


@pytest.mark.parametrize("before,keys,after", [
    ("foo bar", "M-d", " bar"),
    ("foo bar", "C-k C-y C-y", "foo barfoo bar"),
    ("a\nb\nc", "C-k C-k C-k C-e C-y", "\nca\nb".replace("\nca\nb", "a\nb\nc")),
    ("foo bar", "C-@ M-f C-w C-e C-y", " barfoo"),
    ("foo bar", "C-@ M-f M-w C-e C-y", "foo barfoo"),
    ("abc", "C-x h C-w x", "x"),
    ("ab", "C-u 5 z", "zzzzzab"),
    ("ab", "C-e C-t", "ba"),
    ("foo bar", "M-u", "FOO bar"),
    ("foo bar", "M-c", "Foo bar"),
    ("foo bar foo", "C-s bar C-m x", "foo barx foo"),
    ("foo bar foo", "C-s foo C-s <enter> x", "foo bar foox"),
    ("foo bar", "C-s bar C-a x", "xfoo bar"),
    ("a a a", "M-% a<enter> b<enter> y n y", "b a b"),
    ("a a a", "M-% a<enter> b<enter> !", "b b b"),
    ("ab", "xyz C-_", "ab"),
    ("ab", "xyz C-_ M-_", "xyzab"),
    ("one two", "M-d C-f M-d C-e C-y M-y", " one"),
    ("a\nb", "M-> C-p x", "a\nb".replace("a", "ax")),
])
def test_emacs(before, keys, after):
    keys = keys.replace("C-m", "<enter>")
    assert text(press(app_with(before, "emacs"), keys)) == after


@pytest.mark.parametrize("before,keys,after", [
    ("a\nb\nc", "C-k C-k C-u C-u", "a\nb\na\nb\nc"),
    ("a\nb", "C-n C-k C-u", "a\nb\n"),
    ("foo bar", "M-a C-@ M-6 C-e C-u", "foo barfoo"),
    ("foo bar", "M-A C-@ C-k", " bar"),
    ("foo", "xy M-u", "foo"),
    ("foo", "xy M-u M-e", "xyfoo"),
    ("a b", "C-w b<enter> x", "a xb"),
    ("a b a", "C-\\ a<enter> z<enter> a", "z b z"),
    ("a\nb\nc", "C-_ 3<enter> x", "a\nb\nxc"),
])
def test_nano(before, keys, after):
    assert text(press(app_with(before, "nano"), keys)) == after


def test_state_is_shared_across_modes():
    app = app_with("one\ntwo", "nano")
    press(app, "C-k")                       # nano cuts a line
    press(app, "<f2> p")                    # neovim pastes it below
    assert text(app) == "two\none"
    press(app, "<f3> M-> ! <f2> u")         # emacs types, neovim undoes
    assert text(app) == "two\none"
    press(app, "u u")
    assert text(app) == "one\ntwo"
    assert not app.buf.modified
    press(app, "ihi <f1> M-u")              # leave insert mode by switching
    assert text(app) == "one\ntwo"
    press(app, "<f2>")
    assert app.keymap.state == "NORMAL"


def test_switch_during_prompt_and_from_commands():
    app = press(app_with("a", "emacs"), "C-x C-f <f1>")
    assert app.mode == "nano" and app.prompt is None
    press(app, "M-2")
    press(app, ":emacs<enter>")
    assert app.mode == "emacs"
    press(app, "M-x nano<enter>")
    assert app.mode == "nano"


def test_file_round_trip(tmp_path):
    for data in (b"", b"\n", b"a\n", b"a", b"a\r\nb\r\n", b"\xff\xfe\nq\n", b"a\r\nb\n"):
        p = tmp_path / "f"
        p.write_bytes(data)
        app = App([str(p)], "neovim")
        press(app, ":w<enter>")
        assert p.read_bytes() == data


def test_save_and_quit(tmp_path):
    p = tmp_path / "f"
    press(app := App([str(p)], "neovim"), "ihi<esc>:q<enter>")
    assert not app.quit and "E37" in app.msg
    press(app, ":wq<enter>")
    assert app.quit and p.read_text() == "hi\n"

    press(app := App([str(p)], "emacs"), "x C-x C-c")
    assert not app.quit
    press(app, "y")
    assert app.quit and p.read_text() == "xhi\n"

    press(app := App([str(p)], "nano"), "y C-x y <enter>")
    assert app.quit and p.read_text() == "yxhi\n"


def test_vim_write_elsewhere_keeps_name(tmp_path):
    p, q = tmp_path / "p", tmp_path / "q"
    p.write_text("a\n")
    app = press(App([str(p)], "neovim"), f"x:w<spc>{q}<enter>")
    assert q.read_text() == "\n"
    assert app.buf.path == str(p) and app.buf.modified


def test_external_change(tmp_path):
    p = tmp_path / "f"
    p.write_text("a\n")
    app = App([str(p)], "nano")
    p.write_text("changed\n")
    app.check_disk()
    assert text(app) == "changed" and not app.buf.modified
    press(app, "x")
    p.write_text("again, longer\n")
    app.check_disk()
    assert text(app) == "xchanged"
    press(app, "C-s n")
    assert p.read_text() == "again, longer\n"
    press(app, "C-s y")
    assert p.read_text() == "xchanged\n"


def test_multiple_buffers(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("A\n")
    app = App([str(a), str(b)], "neovim")
    press(app, ":bn<enter>iB<esc>:wq<enter>")
    assert app.quit and b.read_text() == "B\n"


def test_nano_escape_means_alt():
    assert text(press(app_with("foo", "nano"), "xy <esc>u")) == "foo"


def test_paste_replaces_visual_selection():
    app = press(app_with("foo bar", "neovim"), "viw")
    app.handle(Paste("5"))
    assert text(app) == "5 bar"


@pytest.mark.parametrize("key", [
    "a", "é", " ", "C-a", "C-@", "C-_", "C-\\\\"[:3], "M-x", "M->", "C-M-h", "<enter>", "<tab>", "<bs>", "<esc>",
    "<up>", "C-<left>", "M-<bs>", "S-<pgup>", "<pgdn>", "<home>", "<del>", "<f1>", "<f5>", "<f12>", "C-M-<right>"])
def test_encode_reverses_decoder(key):
    d = Decoder()
    assert [k for k, _ in d.feed(encode(key)) + d.flush()] == [key]


def test_decoder():
    d = Decoder()
    names = lambda data: [k for k, _ in d.feed(data)]
    assert names(b"a\x01\x1bx\r\x7f") == ["a", "C-a", "M-x", "<enter>", "<bs>"]
    assert names(b"\x1b[A\x1bOB\x1b[1;5C\x1b[5;2~\x1bOP\x1b[15~") == \
        ["<up>", "<down>", "C-<right>", "S-<pgup>", "<f1>", "<f5>"]
    assert names(b"\x1b[") == [] and names(b"A") == ["<up>"]
    assert names(b"\x1b") == [] and d.waiting and [k for k, _ in d.flush()] == ["<esc>"]
    assert names("é".encode()[:1]) == [] and names("é".encode()[1:]) == ["é"]
    out = names(b"\x1b[200~a\r\nb\x1b[201~c")
    assert out == ["a\nb", "c"] and isinstance(out[0], Paste)
