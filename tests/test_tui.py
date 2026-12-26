"""End-to-end: run the real program on a pty and look at the screen."""
import fcntl
import os
import pty
import select
import signal
import struct
import sys
import termios
import time

import pytest

from v_edit.terminal import Screen, Stream, Terminal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Session:
    def __init__(self, *args, cols=90, rows=30, cwd=None):
        self.screen = Screen(cols, rows, lambda data: None)
        self.stream = Stream(self.screen)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd or ROOT)
            os.environ.update(TERM="xterm-256color", SHELL="/bin/sh", PS1="$ ", LC_ALL="C.UTF-8", PYTHONPATH=ROOT)
            os.execv(sys.executable, [sys.executable, "-m", "v_edit", *args])
        self.resize(cols, rows)

    def resize(self, cols, rows):
        self.screen.resize(rows, cols)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def pump(self, seconds=0.15):
        end = time.time() + seconds
        while time.time() < end:
            if select.select([self.fd], [], [], 0.02)[0]:
                try:
                    self.stream.feed(os.read(self.fd, 65536).decode("utf-8", "replace"))
                except OSError:
                    return

    def send(self, data):
        os.write(self.fd, data.encode())
        self.pump()

    @property
    def text(self):
        return "\n".join(self.screen.display)

    def wait(self, what, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            if what in self.text:
                return
            self.pump(0.05)
        raise AssertionError(f"{what!r} never appeared on:\n{self.text}")

    def exit_code(self, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            self.pump(0.05)
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                return os.waitstatus_to_exitcode(status)
        raise AssertionError("still running:\n" + self.text)


@pytest.fixture
def start():
    open_ = []

    def go(*args, **kw):
        s = Session(*args, **kw)
        open_.append(s)
        s.wait("F1 nano")
        return s
    yield go
    for s in open_:
        try:
            os.kill(s.pid, signal.SIGKILL)
            os.waitpid(s.pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
        os.close(s.fd)


def test_tour(start, tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("hello\tworld 世界\n")
    s = start(str(f))
    s.wait("^X Exit")
    s.send("nano ")
    s.send("\x1bOQ")
    s.wait("neovim")
    assert "^X Exit" not in s.text
    s.send("A vim")
    s.wait("-- INSERT --")
    s.send("\x1bOR")
    s.wait("-UUU:**-")
    s.send("\x05 emacs\x18\x13")
    s.wait("Wrote 1 lines")
    assert f.read_text() == "nano hello\tworld 世界 vim emacs\n"

    s.send("\x1bOS")
    s.wait("── terminal")
    s.send(f"echo sum$((40+2)); echo more >> {f}\r")
    s.wait("sum42")
    assert "nano hello" in s.text           # file and shell are both on screen
    s.send("\x1bOP")
    s.wait("reloaded")
    s.wait("more")
    s.send("\x1bOS\x1b[15~")                # focus, zoom
    s.wait("sum42")
    assert "nano hello" not in s.text
    s.send("exit\r")
    s.wait("^X Exit")
    s.send("\x18")
    assert s.exit_code() == 0


def test_paste_unicode_and_resize(start, tmp_path):
    s = start("-m", "neovim", str(tmp_path / "n"))
    s.send("i\x1b[200~  one\n  two é\x1b[201~\x1b")
    s.pump(0.2)
    s.resize(40, 12)
    s.pump(0.3)
    s.wait("two é")
    s.resize(20, 5)
    s.pump(0.3)
    s.send("\x1bOS")
    s.resize(100, 40)
    s.pump(0.3)
    s.send("echo big$((1+1))\r")
    s.wait("big2")
    s.send("\x1bOQ:wq\r")
    assert s.exit_code() == 0
    assert (tmp_path / "n").read_text() == "  one\n  two é\n"


def test_full_screen_program_inside_terminal(start, tmp_path):
    (tmp_path / "x").write_text("".join(f"row {i}\n" for i in range(200)))
    s = start("-m", "terminal", cwd=str(tmp_path))
    s.send("echo before; less x\r")
    s.wait("row 5")
    s.send("G")
    s.wait("row 199")
    s.send("q")
    s.wait("before")
    s.send("seq 500 600\r")
    s.wait("600")
    s.send("\x1b[5;2~")
    s.wait("scrolled back")


def test_unsaved_work_is_rescued_on_hangup(start, tmp_path):
    f = tmp_path / "f"
    s = start(str(f))
    s.send("precious")
    os.kill(s.pid, signal.SIGTERM)
    assert s.exit_code() == 1
    assert (tmp_path / "f.v_edit-rescue").read_text() == "precious\n"


def test_screen_extensions():
    replies = []
    scr = Screen(10, 4, replies.append)
    st = Stream(scr)
    st.feed("main\x1b[?1049h\x1b[Halt-\x1b[3b\x1b[?1049l")
    assert scr.display[0].strip() == "main"
    st.feed("\r\n1\r\n2\r\n3\r\n4")
    assert "".join(c.data for c in scr.scrollback[0]).strip() == "main"
    st.feed("\x1b[c")
    assert replies


def test_terminal_filters_sequences_pyte_misreads(monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/cat")
    t = Terminal(20, 5)
    try:
        for chunk in (b"\x1b[>4;2", b"mA\x1bP+q54", b"4e\x1b", b"\\B\x1b[?4mC"):
            t.feed(chunk)
        row = t.screen.buffer[0]
        assert "".join(row[i].data for i in range(3)) == "ABC"
        assert not row[0].underscore and not row[2].underscore
    finally:
        t.close()


def color_of(s, word):
    for y, line in enumerate(s.screen.display):
        if word in line:
            return s.screen.buffer[y][line.index(word)].fg
    raise AssertionError(f"{word!r} not on screen")


def test_colours_in_every_mode(start, tmp_path):
    f = tmp_path / "a.py"
    f.write_text("def spam():\n    return 'text'\n")
    s = start(str(f))
    s.pump(0.3)
    for key in ("\x1bOP", "\x1bOQ", "\x1bOR", "\x1bOS"):
        s.send(key)
        assert color_of(s, "return") == "magenta"
        assert color_of(s, "'text'") == "green"
    s.send("\x1bOQ:syntax off\r")
    assert color_of(s, "return") == "default"
    s.send("\x1bOP\x1by")
    assert color_of(s, "return") == "magenta"
