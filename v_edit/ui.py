"""Curses front end: draws the App and feeds it keys."""
import curses
import os
import select
import signal
import sys
import unicodedata

from pyte.graphics import FG_BG_256

from .app import MODES, App
from .keys import Decoder, Mouse
from .mouse import MouseHandler
from .syntax import Highlighter
from .terminal import Terminal

TAB = 8
NAMES = {"black": 0, "red": 1, "green": 2, "brown": 3, "blue": 4, "magenta": 5, "cyan": 6, "white": 7}
NAMES.update({"bright" + n: i + 8 for n, i in list(NAMES.items())})
NAMES.update(brightyellow=11, yellow=3, bfightmagenta=13)   # (sic) pyte's own typo
HEX = {h: i for i, h in reversed(list(enumerate(FG_BG_256)))}

# Style -> (colour, attribute). The 16 basic colours follow the user's theme.
THEME = {
    "comment": (6, 0), "keyword": (5, 0), "string": (2, 0), "constant": (1, 0), "type": (3, 0),
    "function": (4, curses.A_BOLD), "builtin": (6, 0), "preproc": (5, 0), "escape": (1, 0),
    "heading": (4, curses.A_BOLD), "strong": (-1, curses.A_BOLD), "emph": (-1, curses.A_UNDERLINE),
    "deleted": (1, 0),
}
GREY = 244      # for comments, where 256 colours are available


def color_index(name):
    """Map a pyte colour to an xterm palette index (-1 for the default)."""
    if name == "default":
        return -1
    if name in NAMES:
        return NAMES[name]
    if name not in HEX:
        try:
            rgb = [int(name[i:i + 2], 16) for i in (0, 2, 4)]
        except ValueError:
            return -1
        HEX[name] = min(range(16, 256), key=lambda i: sum(
            (a - int(FG_BG_256[i][j * 2:j * 2 + 2], 16)) ** 2 for j, a in enumerate(rgb)))
    return HEX[name]


def cell(ch, col):
    """Text shown for a character at a display column."""
    if ch == "\t":
        return " " * (TAB - col % TAB)
    o = ord(ch)
    if o < 32 or o == 127:
        return "^" + chr(o ^ 64)
    if 0xD800 <= o <= 0xDFFF or 0x80 <= o < 0xA0:
        return "\ufffd"
    return ch


def width(s):
    if s.isascii():
        return len(s)
    n = 0
    for ch in s:
        if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
            continue
        n += 2 if unicodedata.east_asian_width(ch) in "WF" else 1
    return n


def layout(line):
    """[(display column, text)] per character, plus the total width."""
    out, col = [], 0
    for ch in line:
        s = cell(ch, col)
        out.append((col, s))
        col += width(s)
    return out, col


class UI:
    def __init__(self, scr, paths, mode):
        self.scr = scr
        curses.raw()
        curses.nonl()
        curses.curs_set(1)
        scr.keypad(False)
        scr.leaveok(False)
        self.pairs = {}
        self.colors = 0
        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            self.colors = curses.COLORS
        self.styles = {k: self.attr(fg, -1, extra) for k, (fg, extra) in THEME.items()}
        if self.colors >= 256:
            self.styles["comment"] = self.attr(GREY)
        self.size = scr.getmaxyx()
        self.app = App(paths, mode, terminal=self.make_terminal)
        self.tabs = []          # (start, end) columns of the mode names in the header
        self.shortcuts = []     # (row, start, end, key) of nano's clickable shortcuts
        self.mouse = MouseHandler(self)
        self.mouse_on = False

    # ---- helpers ----------------------------------------------------------------
    def attr(self, fg=-1, bg=-1, extra=0):
        if not self.colors:
            return extra
        fg = fg % 8 if fg >= self.colors else fg
        bg = bg % 8 if bg >= self.colors else bg
        if (fg, bg) == (-1, -1):
            return extra
        if (fg, bg) not in self.pairs:
            n = len(self.pairs) + 1
            if n >= min(curses.COLOR_PAIRS, 32767):
                return extra
            curses.init_pair(n, fg, bg)
            self.pairs[fg, bg] = n
        return curses.color_pair(self.pairs[fg, bg]) | extra

    def put(self, y, x, s, attr=0):
        h, w = self.size
        if not (0 <= y < h and 0 <= x < w):
            return
        while width(s) > w - x:
            s = s[:min(len(s) - 1, w - x)]
        try:
            self.scr.addstr(y, x, s, attr)
        except curses.error:    # writing the bottom-right cell always "fails"
            pass

    def bar(self, y, left, right="", attr=curses.A_REVERSE):
        w = self.size[1]
        gap = w - width(left) - width(right)
        self.put(y, 0, left + " " * gap + right if gap > 0 else left + " " * max(0, w - width(left)), attr)

    def highlighter(self):
        """The current buffer's highlighter, or None when colours are off."""
        if not self.app.syntax or not self.colors:
            return None
        b = self.app.buf
        if not hasattr(b, "highlighter"):
            b.highlighter = Highlighter(b)
        return b.highlighter

    # ---- geometry ------------------------------------------------------------------
    def split(self):
        """(editor rows, terminal rows) of the area between header and footer."""
        h = self.size[0]
        app = self.app
        foot = 1 if app.term_shown and app.term_zoom else 2 + len(app.keymap.help_lines())
        free = max(2, h - 1 - foot)
        if not app.term_shown:
            return free, 0
        if app.term_zoom:
            return 0, free
        t = max(1, min(free - 2, free // 2))
        return free - t - 1, t      # one row for the divider

    def terminal_top(self):
        rows = self.split()[0]
        return 1 + rows + (1 if rows else 0)

    def gutter(self):
        return len(str(len(self.app.buf.lines))) + 2 if self.app.numbers else 0

    def make_terminal(self):
        h, w = self.size
        return Terminal(w, max(1, h // 2 - 2))

    # ---- drawing ---------------------------------------------------------------------
    def draw(self):
        app = self.app
        self.scr.erase()
        rows, trows = self.split()
        self.header()
        cursor = None
        if rows:
            app.height = rows
            cursor = self.editor(1, rows)
            self.footer(1 + rows + (trows + 1 if trows else 0), 1 + rows)
        if trows:
            y = self.terminal_top()
            if rows:
                live = app.mode == "terminal"
                note = f"scrolled back {app.term.offset} " if app.term.offset else ""
                label = "── terminal " + ("(F4 hide, F5 zoom) " if live else "(F4 focus) ") + note
                self.put(y - 1, 0, label + "─" * max(0, self.size[1] - len(label)), curses.A_BOLD if live else curses.A_DIM)
            elif app.msg or app.term.offset:
                self.put(self.size[0] - 1, 0, app.msg or f"scrolled back {app.term.offset}")
            app.term.resize(self.size[1], trows)
            t = self.terminal(y)
            if app.mode == "terminal":
                cursor = t
        if app.prompt and app.mode != "terminal":
            label, text, pos = app.prompt
            y, w = self.size[0] - 1 - len(app.keymap.help_lines()), self.size[1]
            shown = "".join(cell(c, 0) if c != "\t" else " " for c in text)
            x = width(label) + width(shown[:pos])
            line = label + shown
            while x >= w and line:      # keep the end of long input visible
                x -= width(line[0])
                line = line[1:]
            self.put(y, 0, " " * w)
            self.put(y, 0, line)
            cursor = (y, x)
        try:
            curses.curs_set(1 if cursor else 0)
        except curses.error:
            pass
        if cursor:
            h, w = self.size
            self.scr.move(max(0, min(cursor[0], h - 1)), max(0, min(cursor[1], w - 1)))
        self.scr.refresh()

    def header(self):
        app, b = self.app, self.app.buf
        name = getattr(b, "title", None) or b.path or "[No Name]"
        many = f" ({app.index + 1}/{len(app.buffers)})" if len(app.buffers) > 1 else ""
        self.bar(0, "", f"{'* ' if b.modified else ''}{name}{many} ")
        x = 0
        self.tabs = []
        for i, m in enumerate(MODES):
            label = f" F{i + 1} {m} "
            on = m == app.mode
            self.put(0, x, label, curses.A_BOLD if on else curses.A_REVERSE)
            self.tabs.append((x, x + len(label)))
            x += len(label)

    def editor(self, y0, rows):
        app, b = self.app, self.app.buf
        w = self.size[1]
        r, c = b.cur = b.clamp(b.cur)
        if r < b.top or r >= b.top + rows:
            far = r < b.top - rows or r >= b.top + 2 * rows
            b.top = max(0, r - rows // 2) if far else (r if r < b.top else r - rows + 1)
        gutter = self.gutter()
        view = max(1, w - gutter)
        cells, total = layout(b.lines[r])
        cx = cells[c][0] if c < len(cells) else total
        if cx < b.left:
            b.left = max(0, cx - view // 4)
        elif cx >= b.left + view:
            b.left = cx - view + max(1, view // 4)
        hl = self.highlighter()
        if hl:
            hl.step(0.015)
        sel = app.keymap.selection() if app.mode != "terminal" else None
        for y in range(rows):
            row = b.top + y
            if row >= len(b.lines):
                if app.editor == "neovim":
                    self.put(y0 + y, 0, "~", self.attr(4))
                continue
            if gutter:
                self.put(y0 + y, 0, f"{row + 1:>{gutter - 1}} ", self.attr(3))
            self.text_line(y0 + y, gutter, view, row, sel, hl.rows[row] if hl else ())
        return y0 + r - b.top, gutter + cx - b.left

    def text_line(self, y, x0, view, row, sel, spans):
        b = self.app.buf
        line = b.lines[row][:b.left + view + 1000]
        marks = {i: self.styles[k] for s, e, k in spans for i in range(s, min(e, len(line)))}
        if self.app.hl:
            hit = self.attr(0, 3)
            for m in self.app.hl.finditer(line):
                for i in range(m.start(), m.end()):
                    marks[i] = hit
        size = len(line)
        if sel and sel[0][0] <= row <= sel[1][0]:
            lo = sel[0][1] if row == sel[0][0] else 0
            hi = sel[1][1] if row == sel[1][0] else size + 1
            for i in range(lo, hi):
                marks[i] = curses.A_REVERSE
            if row < sel[1][0] or (sel[2] and not size):
                line += " "     # show the selected line break
                marks[size] = curses.A_REVERSE
        cells, _ = layout(line)
        run, at, attr = "", 0, 0
        for i, (col, s) in enumerate(cells):
            x = col - b.left
            if x + width(s) <= 0:
                continue
            if x >= view:
                break
            if x < 0:       # a tab or wide character cut by the left edge
                s, x = " " * (width(s) + x), 0
            if x + width(s) > view:
                s = " " * (view - x)
            a = marks.get(i, 0)
            if a != attr and run:
                self.put(y, x0 + at, run, attr)
                run = ""
            if not run:
                at, attr = x, a
            run += s
        if run:
            self.put(y, x0 + at, run, attr)

    def footer(self, y, status_y):
        """Status line, message line and (in nano) the shortcut bar."""
        app, b = self.app, self.app.buf
        km = app.keymap
        r, c = b.cur
        pct = "All" if len(b.lines) <= app.height else f"{100 * (r + 1) // len(b.lines)}%"
        left = {"neovim": f" {getattr(b, 'title', None) or b.name}{' [+]' if b.modified else ''}",
                "emacs": km.status(), "nano": " nano"}[app.editor]
        self.bar(y, left, f"{r + 1},{c + 1}  {pct} ")
        self.put(y + 1, 0, app.msg or (km.status() if app.editor == "neovim" and app.mode != "terminal" else ""),
                 0 if app.msg else curses.A_BOLD)
        self.shortcuts = []
        for i, items in enumerate(km.help_lines()):
            step = max(12, self.size[1] // len(items))
            for j, (key, what) in enumerate(items):
                if (j + 1) * step <= self.size[1] + step // 2:
                    name = "C-" + key[1:].lower() if key[0] == "^" else "M-" + key[2:].lower()
                    self.shortcuts.append((y + 2 + i, j * step, (j + 1) * step, name))
                    self.put(y + 2 + i, j * step, key, curses.A_REVERSE)
                    self.put(y + 2 + i, j * step + len(key) + 1, what[:step - len(key) - 2])

    def terminal(self, y0):
        term = self.app.term
        for y, row in enumerate(term.rows()):
            run, at, last = "", 0, None
            for x, ch in enumerate(row[:self.size[1]]):
                if not ch.data:     # right half of a wide character
                    continue
                key = (ch.fg, ch.bg, ch.bold, ch.reverse, ch.underscore, ch.italics)
                if key != last and run:
                    self.put(y0 + y, at, run, self.cell_attr(last))
                    run = ""
                if not run:
                    at, last = x, key
                run += ch.data
            if run.strip() or (last and (last[1] != "default" or last[3])):
                self.put(y0 + y, at, run, self.cell_attr(last))
        if term.offset or term.screen.cursor.hidden:
            return None
        return y0 + term.screen.cursor.y, term.screen.cursor.x

    def cell_attr(self, key):
        fg, bg, bold, reverse, under, italic = key
        extra = (bold and curses.A_BOLD) | (reverse and curses.A_REVERSE) | (under and curses.A_UNDERLINE)
        return self.attr(color_index(fg), color_index(bg), extra | (italic and curses.A_ITALIC))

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
                    app.term.read()
                    if not app.term.alive:
                        app.terminal_closed()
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
            os.write(1, data)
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
            for path in ui.app.rescue():
                print(f"Unsaved changes kept in {path}", file=sys.stderr)
