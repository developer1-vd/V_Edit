import base64
import os
import shutil
import subprocess

import pytest

from test_modes import app_with, press, text
from test_mouse import drag
from test_tui import start  # noqa: F401  (fixture)
from v_edit import clipboard


class Fake:
    def __init__(self, text=None):
        self.text, self.sets = text, 0

    def set(self, text):
        self.text, self.sets = text, self.sets + 1

    def get(self):
        return self.text


def app_and_clip(content, mode, clip=None):
    app = app_with(content, mode)
    app.clipboard = Fake(clip)
    return app, app.clipboard


@pytest.mark.parametrize("mode,copy,got", [
    ("nano", "M-6", "one\n"), ("nano", "C-k C-k", "one\ntwo\n"), ("neovim", "yw", "one"),
    ("neovim", "yy", "one\n"), ("neovim", "dd", "one\n"), ("emacs", "C-k", "one"), ("emacs", "M-d", "one")])
def test_copies_reach_the_system(mode, copy, got):
    app, clip = app_and_clip("one\ntwo", mode)
    press(app, copy)
    app.flush_clipboard()
    assert clip.text == got and clip.sets == 1


@pytest.mark.parametrize("mode,keys,after", [
    ("nano", "C-u", "EXTone"), ("neovim", "P", "EXTone"), ("emacs", "C-y", "EXTone"), ("neovim", '"+P', "EXTone"),
    ("neovim", "yyP", "one\none"),                          # a newer copy of ours wins
    ("neovim", '"ayyP', "one\none"),
    ("neovim", ":set<spc>clipboard=<enter> yyP", "one\none"),
    ("neovim", ':set<spc>clipboard=<enter> yw"+P', "EXTone"),
])
def test_pastes_from_the_system(mode, keys, after):
    app, _ = app_and_clip("one", mode, "EXT")
    assert text(press(app, keys)) == after


def test_external_lines_paste_linewise_in_vim():
    app, _ = app_and_clip("one", "neovim", "a\r\nb\r\n")
    assert text(press(app, "p")) == "one\na\nb"


def test_round_trip_keeps_linewise_and_notices_new_text():
    app, clip = app_and_clip("one\ntwo", "neovim")
    press(app, "yw")
    app.flush_clipboard()
    press(app, "P")
    assert text(app) == "oneone\ntwo" and len(app.clips) == 1
    clip.text = "new"
    press(app, "0P")
    assert text(app) == "newoneone\ntwo"
    press(app, "<f3> C-a C-y M-y")      # emacs can still reach the older one
    assert text(app) == "onenewoneone\ntwo"


def test_registers_and_setting():
    app, clip = app_and_clip("one two", "neovim")
    press(app, '"ayw')
    app.flush_clipboard()
    assert clip.text is None
    press(app, ":set<spc>clipboard=<enter> ywx")
    app.flush_clipboard()
    assert clip.text is None
    press(app, '"+yw')
    app.flush_clipboard()
    assert clip.text == "ne "


def test_failure_is_reported_and_harmless():
    app, clip = app_and_clip("one", "nano")
    clip.set = lambda text: 1 / 0
    press(app, "M-6")
    app.flush_clipboard()
    assert "not to the system clipboard" in app.msg
    clip.get = lambda: None
    assert text(press(app, "C-u")) == "one\none"


def test_osc52(monkeypatch):
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "TMUX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(clipboard.sys, "platform", "linux")
    sent = []
    c = clipboard.find(sent.append)
    c.set("hé")
    assert sent == [b"\x1b]52;c;" + base64.b64encode("hé".encode()) + b"\x07"] and c.get() is None
    with pytest.raises(OSError):
        c.set("x" * 100000)
    assert clipboard.find() is None


def test_select_terminal_output(start):  # noqa: F811
    s = start("-m", "terminal")
    s.send("echo abc; echo de''f\r")
    s.wait("def")
    y = next(i for i, l in enumerate(s.screen.display) if l.startswith("abc"))
    drag(s, (1, y), (2, y), (1, y + 1))
    s.wait("Copied 5 characters")


@pytest.mark.skipif(not (os.environ.get("DISPLAY") and shutil.which("xclip")), reason="needs X and xclip")
def test_real_clipboard(start, tmp_path):  # noqa: F811
    xclip = ["xclip", "-selection", "clipboard"]
    f = tmp_path / "f"
    f.write_text("héllo 世界\n")
    s = start("-m", "neovim", str(f))
    s.send("yy")
    s.pump(0.3)
    assert subprocess.run([*xclip, "-o"], stdout=subprocess.PIPE, timeout=3).stdout.decode() == "héllo 世界\n"
    subprocess.run(xclip, input=b"outside", stdout=subprocess.DEVNULL, check=True)
    s.send("\x1bOP\x15")
    s.wait("outsidehéllo")
    s.send("\x1bOQ:q!\r")
    assert s.exit_code() == 0
