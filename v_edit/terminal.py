"""Terminal mode: a real shell on a pty, drawn through a pyte screen."""
import codecs
import fcntl
import os
import pty
import re
import signal
import struct
import termios
from collections import deque

import pyte
from pyte.screens import Margins

# Sequences pyte would misread: DCS/SOS/PM/APC strings, and CSI sequences with
# private prefixes other than "?" (or "?...m"), which it takes for plain SGR.
_JUNK = re.compile(r"\x1b[PX^_].*?(?:\x1b\\|\x07)|\x1b\[[<=>][0-9;:]*[ -/]*[@-~]|\x1b\[\?[0-9;]*[mu]", re.S)
_TAIL = re.compile(r"\x1b(?:[PX^_][^\x1b\x07]*\x1b?|\[[<=>?]?[0-9;:]*[ -/]*)?\Z")


class Screen(pyte.Screen):
    """pyte screen plus scrollback, the alternate screen and device replies."""

    def __init__(self, cols, rows, reply):
        self.reply = reply
        self.scrollback = deque(maxlen=5000)
        self.main = None        # saved (buffer, cursor) while on the alternate screen
        super().__init__(cols, rows)

    def write_process_input(self, data):
        self.reply(data.encode())

    def index(self):
        top, bottom = self.margins or Margins(0, self.lines - 1)
        if self.cursor.y == bottom and top == 0 and self.main is None:
            row = self.buffer[0]
            self.scrollback.append([row[x] for x in range(self.columns)])
        super().index()

    def set_mode(self, *modes, **kw):
        if kw.get("private") and {47, 1047, 1049} & set(modes) and self.main is None:
            self.main = ({y: dict(row) for y, row in self.buffer.items()}, self.cursor.x, self.cursor.y)
            super().erase_in_display(2)
        super().set_mode(*modes, **kw)

    def reset_mode(self, *modes, **kw):
        super().reset_mode(*modes, **kw)
        if kw.get("private") and {47, 1047, 1049} & set(modes) and self.main is not None:
            (rows, x, y), self.main = self.main, None
            self.set_margins()
            for i in range(self.lines):
                self.buffer[i].clear()
                self.buffer[i].update(rows.get(i, {}))
            self.cursor.x, self.cursor.y = min(x, self.columns - 1), min(y, self.lines - 1)
            self.dirty.update(range(self.lines))

    def report_device_status(self, mode=0, **kw):
        if not kw.get("private"):
            super().report_device_status(mode)

    def repeat(self, count=1, *_, **kw):
        if self.last:
            self.draw(self.last * max(1, count))

    last = ""

    def draw(self, data):
        super().draw(data)
        self.last = data[-1:]

    def scroll_up(self, count=1, *_, **kw):
        self._scroll(self.delete_lines, count)

    def scroll_down(self, count=1, *_, **kw):
        self._scroll(self.insert_lines, count)

    def _scroll(self, fn, count):
        x, y = self.cursor.x, self.cursor.y
        self.cursor.y = self.margins.top if self.margins else 0
        fn(max(1, count))
        self.cursor.x, self.cursor.y = x, y


class Stream(pyte.Stream):
    csi = {**pyte.Stream.csi, "b": "repeat", "S": "scroll_up", "T": "scroll_down"}
    events = pyte.Stream.events | {"repeat", "scroll_up", "scroll_down"}


class Terminal:
    def __init__(self, cols, rows):
        self.offset = 0     # rows scrolled back
        self.sel = None     # selected cells: (start, end), rows counted from the oldest
        self.alive = True
        self._tail = ""
        self._out = b""
        self._decode = codecs.getincrementaldecoder("utf-8")("replace").decode
        self.screen = Screen(cols, rows, self.write)
        self.stream = Stream(self.screen)
        shell = os.environ.get("SHELL") or "/bin/sh"
        env = {k: v for k, v in os.environ.items() if k not in ("LINES", "COLUMNS")}
        env.update(TERM="xterm-256color", V_EDIT="1")
        # Tk runs threads, so the child must do nothing but exec.
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                os.execvpe(shell, [shell], env)
            except OSError:
                os.execv("/bin/sh", ["/bin/sh"])
            finally:
                os._exit(127)
        os.set_blocking(self.fd, False)
        self._set_size()

    def _set_size(self):
        size = struct.pack("HHHH", self.screen.lines, self.screen.columns, 0, 0)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, size)

    def resize(self, cols, rows):
        s = self.screen
        if (cols, rows) == (s.columns, s.lines):
            return
        cut = s.cursor.y - rows + 1
        if cut > 0:     # keep the cursor's line: scroll the top away ourselves
            for y in range(cut):
                if s.main is None:
                    s.scrollback.append([s.buffer[y][x] for x in range(s.columns)])
            for y in range(s.lines):
                s.buffer[y].clear() if y + cut >= s.lines else s.buffer.__setitem__(y, s.buffer[y + cut])
            s.cursor.y -= cut
        x, y = s.cursor.x, s.cursor.y
        # pyte drops rows from the top when shrinking; we already made room.
        if rows < s.lines:
            for i in range(rows, s.lines):
                s.buffer.pop(i, None)
            s.lines = rows
        s.set_margins()
        s.resize(rows, cols)
        s.cursor.x, s.cursor.y = min(x, cols - 1), min(y, rows - 1)
        self._set_size()

    @property
    def wants_write(self):
        return bool(self._out)

    def write(self, data=b""):
        self._out += data
        try:
            while self._out:
                self._out = self._out[os.write(self.fd, self._out):]
        except BlockingIOError:
            pass
        except OSError:
            self._out = b""

    def send_key(self, key, raw):
        from .keys import Paste
        self.offset = 0
        self.sel = None
        modes = self.screen.mode
        if isinstance(key, Paste):
            text = key.replace("\n", "\r").encode("utf-8", "replace")
            raw = b"\x1b[200~" + text + b"\x1b[201~" if 2004 << 5 in modes else text
        elif 1 << 5 in modes and re.fullmatch(rb"\x1b\[[A-DHF]", raw):
            raw = b"\x1bO" + raw[-1:]       # application cursor keys
        self.write(raw)

    def send_mouse(self, ev, x, y):
        """Report a mouse event at cell x, y. False if the program didn't ask for it."""
        modes = self.screen.mode
        drag = 1002 << 5 in modes or 1003 << 5 in modes
        if not drag and 1000 << 5 not in modes:
            return False
        if ev.motion and not drag:
            return True
        if 1006 << 5 in modes:
            self.write(b"\x1b[<%d;%d;%d%c" % (ev.code, x + 1, y + 1, b"m" if ev.release else b"M"))
        elif x < 223 and y < 223:
            self.write(b"\x1b[M" + bytes([32 + (ev.code | 3 if ev.release else ev.code) & 255, 33 + x, 33 + y]))
        return True

    def read(self):
        """Process pending output; clears `alive` when the shell exits.

        Returns True if there was any output."""
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.close()
            return
        self.feed(data)
        return True

    def feed(self, data):
        self.sel = None     # the text may move under the selection
        text = _JUNK.sub("", self._tail + self._decode(data))
        m = _TAIL.search(text)
        self._tail = m.group() if m and len(m.group()) < 65536 else ""
        if m:
            text = text[:m.start()]
        try:
            self.stream.feed(text)
        except Exception:       # a sequence pyte cannot handle; its parser resets itself
            pass

    def close(self):
        if self.alive:
            self.alive = False
            try:
                os.kill(self.pid, signal.SIGHUP)
            except OSError:
                pass
            os.close(self.fd)
            try:
                os.waitpid(self.pid, os.WNOHANG)
            except OSError:
                pass

    def scroll(self, n):
        self.offset = max(0, min(self.offset + n, len(self.screen.scrollback)))

    # ---- selecting output ----------------------------------------------------------
    def select(self, y, x, extend=False):
        """Start a selection at a visible cell, or extend it to there."""
        here = (len(self.screen.scrollback) - self.offset + y, x)
        self.sel = (self.sel[0] if extend and self.sel else here, here)

    def is_selected(self, y, x):
        if not self.sel or self.sel[0] == self.sel[1]:
            return False
        a, b = sorted(self.sel)
        return a <= (len(self.screen.scrollback) - self.offset + y, x) <= b

    def selected_text(self):
        if not self.sel or self.sel[0] == self.sel[1]:
            return ""
        (r1, c1), (r2, c2) = sorted(self.sel)
        s, back, out = self.screen, self.screen.scrollback, []
        for r in range(r1, r2 + 1):
            row = back[r] if r < len(back) else [s.buffer[r - len(back)][x] for x in range(s.columns)]
            cells = row[c1 if r == r1 else 0:c2 + 1 if r == r2 else None]
            out.append("".join(c.data for c in cells).rstrip())
        return "\n".join(out)

    def rows(self):
        """Visible rows, each a list of pyte cells."""
        s = self.screen
        back = list(s.scrollback)[len(s.scrollback) - self.offset:] if self.offset else []
        live = [[s.buffer[y][x] for x in range(s.columns)] for y in range(s.lines - min(self.offset, s.lines))]
        return (back[:s.lines] + live)[:s.lines]
