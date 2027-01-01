"""Drives the real window. Needs Tk and a display (xvfb-run works)."""
import os
import shutil
import subprocess
import sys
import time

import pytest

tk = pytest.importorskip("tkinter")
if sys.platform != "darwin" and not os.environ.get("DISPLAY"):
    pytest.skip("no display", allow_module_level=True)

from v_edit import gui as gui_module  # noqa: E402
from v_edit.gui import GUI, key_name  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Window:
    def __init__(self, *paths, mode="nano"):
        self.root = tk.Tk()
        self.gui = GUI(self.root, [str(p) for p in paths], mode, "dark")
        self.root.report_callback_exception = self.fail
        self.errors = []
        self.pump(0.2)
        end = time.time() + 5       # without a window manager, focus takes some asking
        while self.root.focus_get() is not self.gui.canvas or not self.gui.focused:
            assert time.time() < end, "the window never got the focus"
            self.gui.canvas.focus_force()
            self.pump(0.05)

    def fail(self, kind, value, tb):
        self.errors.append(value)

    def pump(self, seconds=0.05):
        end = time.time() + seconds
        while time.time() < end and not self.gui.closing:
            self.root.update()
            time.sleep(0.005)
        assert not self.errors, self.errors

    def keys(self, *events):
        for e in events:
            self.gui.canvas.event_generate(f"<{e}>")
        self.pump()

    def type(self, s):
        names = {" ": "space", "\r": "Return", ":": "colon", "$": "dollar", "(": "parenleft", ")": "parenright",
                 "+": "plus", "=": "equal", "!": "exclam", "\x1b": "Escape"}
        self.keys(*(f"KeyPress-{names.get(c, c)}" for c in s))

    def menu(self, action):
        self.gui.then_refresh(action)()
        self.pump()

    def mouse(self, event, col, row, **kw):
        g = self.gui
        g.canvas.event_generate(f"<{event}>", x=int((col + .5) * g.cw), y=int((row + .5) * g.ch), **kw)
        self.pump(0.02)

    @property
    def text(self):
        return "\n".join("".join(c for c, _ in row) for row in self.gui.grid)

    def wait(self, what, timeout=5):
        end = time.time() + timeout
        while what not in self.text:
            assert time.time() < end, f"{what!r} never appeared on:\n{self.text}"
            self.pump(0.05)


@pytest.fixture
def window():
    made = []

    def make(*a, **kw):
        made.append(Window(*a, **kw))
        return made[-1]
    yield make
    for w in made:
        if not w.gui.closing:
            w.gui.finish()


@pytest.fixture
def file(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("def one():\n    return 'two'\n")
    return f


@pytest.mark.parametrize("event,name", [
    (("a", "a", 0), "a"), (("A", "A", 1), "A"), (("eacute", "é", 0), "é"), (("c", "\x03", 4), "C-c"),
    (("C", "\x03", 2 | 4), "C-c"), (("slash", "/", 4), "C-_"), (("space", " ", 4), "C-@"), (("i", "\t", 4), "<tab>"),
    (("bracketleft", "\x1b", 4), "<esc>"), (("x", "x", 8), "M-x"), (("greater", ">", 9), "M->"),
    (("h", "\x08", 12), "C-M-h"), (("Left", "", 4), "C-<left>"), (("Prior", "", 1), "S-<pgup>"),
    (("F4", "", 0), "<f4>"), (("Return", "\r", 0), "<enter>"), (("Shift_L", "", 0), None), (("BackSpace", "\x7f", 8), "M-<bs>"),
    (("at", "@", 128), "@")])
def test_key_names(event, name, monkeypatch):
    monkeypatch.setattr(gui_module, "MAC", False)
    assert key_name(*event) == name


def test_first_frame_is_complete(window, file):
    w = window(file)
    w.wait("^X Exit")
    g = w.gui
    shown = [g.canvas.itemcget(i, "text") for i in g.canvas.find_withtag("r0") if g.canvas.type(i) == "text"]
    assert " F1 nano " in "".join(shown)
    for i in g.canvas.find_withtag("r0"):       # bars run left to right, to the window's edge
        if g.canvas.type(i) == "rectangle":
            x1, _, x2, _ = g.canvas.coords(i)
            assert x1 >= 80 or x2 <= 10 * g.cw + 1
    assert w.root.title() == "a.py - V_Edit"


def test_typing_in_every_mode(window, file):
    w = window(file)
    w.type("xy")
    w.keys("KeyPress-F2")
    w.type("A vim\x1b")
    w.keys("KeyPress-F3", "Control-KeyPress-a")
    w.type("z")
    w.wait("zxydef one(): vim")
    assert w.root.title().startswith("* a.py")
    w.keys("Control-KeyPress-x", "Control-KeyPress-s")
    w.wait("Wrote 2 lines")
    assert file.read_text().startswith("zxydef one(): vim\n")
    w.menu(w.gui.undo)
    w.pump()
    assert "zxy" not in w.text


def test_terminal_and_copying_its_output(window):
    w = window()
    w.keys("KeyPress-F4")
    w.wait("── terminal")
    w.type("echo big$((6+1))\r")
    w.wait("big7")
    y = next(i for i, l in enumerate(w.text.split("\n")) if l.startswith("big7"))
    w.mouse("ButtonPress-1", 0, y)
    w.mouse("B1-Motion", 3, y)
    w.mouse("ButtonRelease-1", 3, y)
    assert w.root.clipboard_get() == "big7"
    w.type("exit\r")
    w.wait("^X Exit")


def test_clipboard_and_mouse(window, file):
    w = window(file, mode="emacs")
    w.mouse("ButtonPress-1", 4, 1)
    w.mouse("B1-Motion", 7, 1)
    w.mouse("ButtonRelease-1", 7, 1)
    w.menu(w.gui.copy)
    assert w.root.clipboard_get() == "one"
    w.root.clipboard_clear()
    w.root.clipboard_append("from outside ")
    w.keys("Control-KeyPress-a", "Control-KeyPress-y")
    w.wait("from outside def one")
    w.menu(w.gui.select_all)
    w.keys("Control-Shift-KeyPress-X")
    assert w.gui.app.buf.lines == [""]
    w.keys("Control-Shift-KeyPress-V")
    w.wait("from outside def one")
    w.keys("KeyPress-F2", "Control-Shift-KeyPress-V")
    assert "\n".join(w.gui.app.buf.lines).count("from outside") == 2


@pytest.mark.skipif(sys.platform == "darwin" or not shutil.which("xclip"), reason="needs X and xclip")
def test_copied_text_outlives_the_window(window, file):
    w = window(file, mode="neovim")
    w.type("yy")
    w.type(":q\r")
    assert w.gui.closing
    out = subprocess.run(["xclip", "-selection", "clipboard", "-o"], stdout=subprocess.PIPE, timeout=3).stdout
    assert out == b"def one():\n"


def test_scrolling_zoom_and_resize(window, tmp_path):
    f = tmp_path / "long"
    f.write_text("".join(f"row {i}\n" for i in range(300)))
    w = window(f)
    w.mouse("Button-5", 5, 5)
    assert w.gui.app.buf.top == 3
    w.gui.on_scrollbar("moveto", "0.5")
    w.wait("row 150")
    rows = w.gui.size[0]
    w.keys("Control-KeyPress-equal", "Control-KeyPress-equal")
    assert w.gui.font_size == 14 and w.gui.size[0] < rows
    w.keys("Control-KeyPress-0")
    w.root.geometry("500x400")
    w.pump(0.3)
    assert w.gui.size[1] == int(w.gui.canvas.winfo_width() // w.gui.cw)
    w.gui.theme.set("light")
    w.menu(w.gui.repaint)
    assert w.gui.canvas["bg"] == gui_module.THEMES["light"]["bg"]


def test_file_menu(window, file, tmp_path, monkeypatch):
    other = tmp_path / "other.txt"
    other.write_text("other file\n")
    w = window(file)
    monkeypatch.setattr(gui_module.filedialog, "askopenfilenames", lambda **kw: (str(other),))
    w.menu(w.gui.open)
    w.wait("other file")
    w.type("x")
    new = tmp_path / "new.txt"
    monkeypatch.setattr(gui_module.filedialog, "asksaveasfilename", lambda **kw: str(new))
    w.gui.save_as()
    assert new.read_text() == "xother file\n" and other.read_text() == "other file\n"

    w.type("y")
    answers = [None, False]
    monkeypatch.setattr(gui_module.messagebox, "askyesnocancel", lambda *a, **kw: answers.pop(0))
    w.gui.quit()                # cancelled
    w.pump()
    assert not w.gui.closing
    w.gui.quit()                # discard
    w.pump()
    assert w.gui.closing and new.read_text() == "xother file\n"


def test_save_warns_about_changes_on_disk(window, file, monkeypatch):
    w = window(file)
    w.type("x")
    file.write_text("someone else's work\n")
    monkeypatch.setattr(gui_module.messagebox, "askyesno", lambda *a, **kw: False)
    assert not w.gui.save()
    assert file.read_text() == "someone else's work\n"


def test_killed_window_rescues_work(tmp_path):
    f = tmp_path / "f"
    f.write_text("x\n")
    code = ("import sys, os, signal, v_edit.gui as g\n"
            "old = g.GUI.__init__\n"
            "def init(self, root, *a):\n"
            "    old(self, root, *a); self.app.buf.insert('precious ')\n"
            "    root.after(200, lambda: os.kill(os.getpid(), signal.SIGTERM))\n"
            "g.GUI.__init__ = init\n"
            f"g.main([{str(f)!r}], 'nano')\n")
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, timeout=20, stderr=subprocess.PIPE)
    assert p.returncode == 1, p.stderr
    assert (tmp_path / "f.v_edit-rescue").read_text() == "precious x\n"
