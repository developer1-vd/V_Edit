"""Draws the App as a grid of character cells.

View knows the layout but not how cells reach the screen: ui.py (curses) and
gui.py (Tk) supply that. A style is a tuple (foreground, background, flags).
Colours are -1 for the default, an xterm palette index, or a pyte colour name.
"""
import unicodedata

from .app import MODES, App
from .mouse import MouseHandler
from .syntax import Highlighter
from .terminal import Terminal

TAB = 8
BOLD, DIM, ITALIC, UNDERLINE, REVERSE = 1, 2, 4, 8, 16
BAR, SELECTED = 32, 64      # header and status bars; selected text
PLAIN = (-1, -1, 0)

# Name -> (colour, flags). The 16 basic colours follow the user's theme.
THEME = {
    "comment": (6, 0), "keyword": (5, 0), "string": (2, 0), "constant": (1, 0), "type": (3, 0),
    "function": (4, BOLD), "builtin": (6, 0), "preproc": (5, 0), "escape": (1, 0),
    "heading": (4, BOLD), "strong": (-1, BOLD), "emph": (-1, UNDERLINE),
    "deleted": (1, 0),
}
GREY = 244      # for comments, where 256 colours are available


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


class View:
    colors = 0      # number of colours available; 0 turns colouring off

    def __init__(self, paths, mode, clipboard=None):
        """Subclasses set `size` (rows, columns) and `colors` first."""
        self.styles = {k: (fg, -1, flags) for k, (fg, flags) in THEME.items()}
        if self.colors >= 256:
            self.styles["comment"] = (GREY, -1, 0)
        self.app = App(paths, mode, terminal=self.make_terminal, clipboard=clipboard)
        self.tabs = []          # (start, end) columns of the mode names in the header
        self.shortcuts = []     # (row, start, end, key) of nano's clickable shortcuts
        self.mouse = MouseHandler(self)

    # ---- for subclasses ------------------------------------------------------------
    def clear(self):
        """Start a new frame."""

    def write(self, y, x, s, style):
        """Draw text that is known to fit."""
        raise NotImplementedError

    def show(self, cursor):
        """Finish the frame; cursor is (row, column) or None."""

    # ---- helpers ----------------------------------------------------------------
    def put(self, y, x, s, style=PLAIN):
        h, w = self.size
        if not (0 <= y < h and 0 <= x < w):
            return
        while width(s) > w - x:
            s = s[:min(len(s) - 1, w - x)]
        if s:
            self.write(y, x, s, style)

    def bar(self, y, left, right="", style=(-1, -1, BAR)):
        w = self.size[1]
        gap = w - width(left) - width(right)
        self.put(y, 0, left + " " * gap + right if gap > 0 else left + " " * max(0, w - width(left)), style)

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
        self.clear()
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
                self.put(y - 1, 0, label + "─" * max(0, self.size[1] - len(label)), (-1, -1, BOLD if live else DIM))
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
        self.show(cursor)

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
            self.put(0, x, label, (-1, -1, BOLD if on else BAR))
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
                    self.put(y0 + y, 0, "~", (4, -1, 0))
                continue
            if gutter:
                self.put(y0 + y, 0, f"{row + 1:>{gutter - 1}} ", (3, -1, 0))
            self.text_line(y0 + y, gutter, view, row, sel, hl.rows[row] if hl else ())
        return y0 + r - b.top, gutter + cx - b.left

    def text_line(self, y, x0, view, row, sel, spans):
        b = self.app.buf
        line = b.lines[row][:b.left + view + 1000]
        marks = {i: self.styles[k] for s, e, k in spans for i in range(s, min(e, len(line)))}
        if self.app.hl:
            hit = (0, 3, 0)
            for m in self.app.hl.finditer(line):
                for i in range(m.start(), m.end()):
                    marks[i] = hit
        size = len(line)
        if sel and sel[0][0] <= row <= sel[1][0]:
            lo = sel[0][1] if row == sel[0][0] else 0
            hi = sel[1][1] if row == sel[1][0] else size + 1
            for i in range(lo, hi):
                marks[i] = (-1, -1, SELECTED)
            if row < sel[1][0] or (sel[2] and not size):
                line += " "     # show the selected line break
                marks[size] = (-1, -1, SELECTED)
        cells, _ = layout(line)
        run, at, attr = "", 0, PLAIN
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
            a = marks.get(i, PLAIN)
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
                 (-1, -1, 0 if app.msg else BOLD))
        self.shortcuts = []
        for i, items in enumerate(km.help_lines()):
            step = max(12, self.size[1] // len(items))
            for j, (key, what) in enumerate(items):
                if (j + 1) * step <= self.size[1] + step // 2:
                    name = "C-" + key[1:].lower() if key[0] == "^" else "M-" + key[2:].lower()
                    self.shortcuts.append((y + 2 + i, j * step, (j + 1) * step, name))
                    self.put(y + 2 + i, j * step, key, (-1, -1, REVERSE))
                    self.put(y + 2 + i, j * step + len(key) + 1, what[:step - len(key) - 2])

    def terminal(self, y0):
        term = self.app.term
        for y, row in enumerate(term.rows()):
            run, at, last = "", 0, None
            for x, ch in enumerate(row[:self.size[1]]):
                if not ch.data:     # right half of a wide character
                    continue
                if term.is_selected(y, x):
                    style = (-1, -1, SELECTED)
                else:
                    style = (ch.fg, ch.bg, ch.bold * BOLD | ch.reverse * REVERSE
                             | ch.underscore * UNDERLINE | ch.italics * ITALIC)
                if style != last and run:
                    self.put(y0 + y, at, run, last)
                    run = ""
                if not run:
                    at, last = x, style
                run += ch.data
            if run.strip() or (last and (last[1] not in ("default", -1) or last[2])):
                self.put(y0 + y, at, run, last)
        if term.offset or term.screen.cursor.hidden:
            return None
        return y0 + term.screen.cursor.y, term.screen.cursor.x

    def read_terminal(self):
        """Process shell output; returns True if there was any."""
        app = self.app
        busy = app.term.read()
        if not app.term.alive:
            app.terminal_closed()
        return busy
