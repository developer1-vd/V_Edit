"""Mouse tests: decoding, then the real program on a pty."""
import pytest

from test_tui import start  # noqa: F401  (fixture)
from v_edit.keys import Decoder, Mouse
from v_edit.terminal import Terminal


def report(code, x, y, release=False):
    return f"\x1b[<{code};{x + 1};{y + 1}{'m' if release else 'M'}"


def click(s, x, y, times=1):
    s.send((report(0, x, y) + report(0, x, y, True)) * times)


def drag(s, *points):
    (x, y), *rest = points
    s.send(report(0, x, y) + "".join(report(32, a, b) for a, b in rest) + report(0, *rest[-1], True))


@pytest.fixture
def lines(tmp_path):
    f = tmp_path / "f.txt"
    f.write_text("one two three\n\ttab 世界 end\n" + "".join(f"line {i}\n" for i in range(3, 101)))
    return f


def test_decoding():
    d = Decoder()
    (a, _), (b, _), (c, _), (k, _) = d.feed(b"\x1b[<0;10;5M\x1b[<32;11;5M\x1b[<65;1;1Mx")
    assert isinstance(a, Mouse) and (a.x, a.y, a.button, a.motion, a.release) == (9, 4, 0, False, False)
    assert b.motion and c.wheel and c.button == 65 and k == "x"
    assert d.feed(b"\x1b[<0;1") == [] and d.feed(b"0;5m")[0][0].release
    assert d.feed(b"\x1b[M !") == []
    old, x = [e for e, _ in d.feed(b'"x')]
    assert (old.x, old.y, old.button, x) == (0, 1, 0, "x")


@pytest.mark.parametrize("mode,cut,out", [
    ("nano", "\x0b", "\x13\x18"), ("neovim", "d", ":wq\r"), ("emacs", "\x17", "\x18\x13\x18\x03")])
def test_select_and_cut(start, lines, mode, cut, out):  # noqa: F811
    s = start("-m", mode, str(lines))
    # Drag over "two " (vim's selection includes the last cell).
    drag(s, (4, 1), (6, 1), (7 if mode == "neovim" else 8, 1))
    s.send(cut)
    s.wait("one three")
    click(s, 13, 2, times=2)                    # the wide word, after a tab
    s.send(cut)
    s.wait("tab  end")
    click(s, 2, 4, times=3)
    s.send(cut)
    s.pump(0.2)
    assert "line 4" not in s.text and "line 5" in s.text
    s.send(out)
    assert s.exit_code() == 0
    assert lines.read_text().startswith("one three\n\ttab  end\nline 3\nline 5\n")


def test_click_places_cursor(start, lines):  # noqa: F811
    s = start("-m", "neovim", str(lines))
    s.send(":set nu\r")
    click(s, 5 + 4, 1)
    s.send("iX")
    s.wait("one Xtwo")
    click(s, 80, 3)                             # past the end, still inserting
    s.send("Y")
    s.wait("line 3Y")
    s.send("\x1bu")
    s.pump(0.1)
    assert "line 3Y" not in s.text and "one Xtwo" in s.text
    s.send("d")
    click(s, 5, 4)                              # cancels the pending d
    s.send("d")
    assert "line 4" in s.text


def test_header_shortcuts_and_toggle(start, lines):  # noqa: F811
    s = start(str(lines))
    assert 1002 << 5 in s.screen.mode
    click(s, 12, 0)
    assert "^X Exit" not in s.text
    click(s, 3, 0)
    s.wait("^X Exit")
    row = next(y for y, l in enumerate(s.screen.display) if "Where Is" in l)
    click(s, s.screen.display[row].index("^W") + 4, row)
    s.wait("Search:")
    s.send("\x03\x1bm")
    s.wait("Mouse support off")
    assert 1002 << 5 not in s.screen.mode


def test_wheel_and_panes(start, lines):  # noqa: F811
    s = start(str(lines))
    s.send(report(65, 5, 5) * 4)
    s.wait("line 13")
    assert "line 12\n" not in s.text.replace(" \n", "\n") and "one two" not in s.text
    s.send(report(64, 5, 5) * 9)
    s.wait("one two three")

    s.send("\x1bOS")
    s.wait("── terminal (F4 hide")
    s.send("seq 900 960\r")
    s.wait("960")
    s.send(report(64, 5, 20))
    s.wait("scrolled back 3")
    s.send(report(65, 5, 3) * 2)                # over the text, terminal keeps focus
    s.wait("line 19")
    assert "line 7" not in s.text
    assert "F4 hide" in s.text
    click(s, 2, 3)
    s.wait("F4 focus")
    click(s, 5, 20)
    s.wait("F4 hide")


def test_events_reach_terminal_programs(monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/cat")
    t = Terminal(20, 5)
    try:
        sent = []
        t.write = sent.append
        press, move, up = Mouse(0, 9, 9, False), Mouse(32, 9, 9, False), Mouse(0, 9, 9, True)
        assert not t.send_mouse(press, 1, 2)
        t.feed(b"\x1b[?1000h")
        assert t.send_mouse(press, 1, 2) and t.send_mouse(move, 1, 2) and t.send_mouse(up, 1, 2)
        assert sent == [b'\x1b[M "#', b'\x1b[M#"#']
        sent.clear()
        t.feed(b"\x1b[?1002h\x1b[?1006h")
        t.send_mouse(move, 1, 2), t.send_mouse(up, 1, 2)
        assert sent == [b"\x1b[<32;2;3M", b"\x1b[<0;2;3m"]
    finally:
        del t.write
        t.close()


def test_wheel_scrolls_pager(start, lines):  # noqa: F811
    s = start("-m", "terminal", cwd=str(lines.parent))
    s.send("less f.txt\r")
    s.wait("line 5")
    s.send(report(65, 5, 20) * 2)
    s.pump(0.3)
    assert "one two three" not in s.text and "line 7" in s.text
