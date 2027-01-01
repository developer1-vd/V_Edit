"""Curses front end: runs V_Edit inside a terminal."""
import curses
import os
import select
import signal

from . import clipboard
from .colors import color_index
from .keys import Decoder, Mouse
from .view import BAR, BOLD, DIM, ITALIC, REVERSE, SELECTED, UNDERLINE, View

FLAGS = {BOLD: curses.A_BOLD, DIM: curses.A_DIM, ITALIC: curses.A_ITALIC, UNDERLINE: curses.A_UNDERLINE,
         REVERSE: curses.A_REVERSE, BAR: curses.A_REVERSE, SELECTED: curses.A_REVERSE}


class UI(View):
    def __init__(self, scr, paths, mode):
        self.scr = scr
        curses.raw()
        curses.nonl()
        curses.curs_set(1)
        scr.keypad(False)
        scr.leaveok(False)
        self.pairs = {}
        self.attrs = {}         # cache: style -> curses attribute
        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            self.colors = curses.COLORS
        self.size = scr.getmaxyx()
        self.mouse_on = False
        super().__init__(paths, mode, clipboard.find(self.write_tty))

    # ---- drawing ------------------------------------------------------------------
    def attr(self, style):
        fg, bg, flags = style
        out = 0
        for flag, value in FLAGS.items():
            if flags & flag:
                out |= value
        fg, bg = color_index(fg), color_index(bg)
        if not self.colors or (fg, bg) == (-1, -1):
            return out
        fg = fg % 8 if fg >= self.colors else fg
        bg = bg % 8 if bg >= self.colors else bg
        if (fg, bg) not in self.pairs:
            n = len(self.pairs) + 1
            if n >= min(curses.COLOR_PAIRS, 32767):
                return out
            curses.init_pair(n, fg, bg)
            self.pairs[fg, bg] = n
        return out | curses.color_pair(self.pairs[fg, bg])

    def clear(self):
        self.scr.erase()

    def write(self, y, x, s, style):
        if style not in self.attrs:
            self.attrs[style] = self.attr(style)
        try:
            self.scr.addstr(y, x, s, self.attrs[style])
        except curses.error:    # writing the bottom-right cell always "fails"
            pass

    def show(self, cursor):
        try:
            curses.curs_set(1 if cursor else 0)
        except curses.error:
            pass
        if cursor:
            h, w = self.size
            self.scr.move(max(0, min(cursor[0], h - 1)), max(0, min(cursor[1], w - 1)))
        self.scr.refresh()

    # ---- main loop -----------------------------------------------------------------------
    def run(self):
        app, dec = self.app, Decoder()
        wake_r, wake_w = os.pipe()
        os.set_blocking(wake_w, False)
        os.set_blocking(wake_r, False)
        signal.set_wakeup_fd(wake_w, warn_on_full_buffer=False)
        signal.signal(signal.SIGWINCH, lambda *_: None)
        self.write_tty(b"\x1b[?2004h")
        try:
            while not app.quit:
                self.set_mouse(app.mouse)
                self.draw()
                reads, writes = [0, wake_r], []
                if app.term:
                    reads.append(app.term.fd)
                    if app.term.wants_write:
                        writes.append(app.term.fd)
                hl = self.highlighter()
                # Never cut the wait for the rest of an escape sequence short.
                wait = 0.05 if dec.waiting else 0 if hl and hl.pending and not app.term_zoom else None
                ready, writable, _ = select.select(reads, writes, [], wait)
                if writable:
                    app.term.write()
                if app.term and app.term.fd in ready:
                    self.read_terminal()
                if wake_r in ready:
                    os.read(wake_r, 1024)
                    self.resized()
                keys = []
                if 0 in ready:
                    data = os.read(0, 65536)
                    if not data:
                        raise SystemExit(1)     # our terminal went away
                    keys = dec.feed(data)
                elif not ready and not writable:
                    keys = dec.flush()
                for key, raw in keys:
                    if isinstance(key, Mouse):
                        self.mouse.handle(key)
                    else:
                        app.handle(key, raw)
                    if app.quit:
                        break
                app.flush_clipboard()
        finally:
            signal.set_wakeup_fd(-1)
            self.set_mouse(False)
            self.write_tty(b"\x1b[?2004l")
            if app.term:
                app.term.close()

    def set_mouse(self, on):
        """Ask the outer terminal for clicks, drags and wheel (SGR encoding)."""
        if on != self.mouse_on:
            self.mouse_on = on
            self.write_tty(b"\x1b[?1002h\x1b[?1006h" if on else b"\x1b[?1006l\x1b[?1002l")

    @staticmethod
    def write_tty(data):
        try:
            while data:
                data = data[os.write(1, data):]
        except OSError:
            pass

    def resized(self):
        try:
            w, h = os.get_terminal_size(0)
        except OSError:
            return
        if (h, w) != self.size and h and w:
            curses.resizeterm(h, w)
            self.size = (h, w)
            self.scr.clear()


def main(paths, mode):
    ui = None

    def go(scr):
        nonlocal ui
        ui = UI(scr, paths, mode)
        ui.run()

    def die(*_):
        raise SystemExit(1)

    for s in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, die)
    os.environ.setdefault("ESCDELAY", "25")
    done = False
    try:
        curses.wrapper(go)
        done = True
    finally:
        if ui and not done:
            ui.app.rescue()
