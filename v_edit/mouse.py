"""Mouse handling: works out what was clicked and acts on it."""
import time

from .buffer import char_class

WHEEL_ROWS = 3
DOUBLE_CLICK = 0.4      # seconds


class MouseHandler:
    def __init__(self, ui):
        self.ui = ui
        self.anchor = None          # where a drag over the text began
        self.picking = False        # dragging over terminal output to copy it
        self.in_terminal = False    # a button was pressed inside a terminal program
        self.last = (0, None, 0)    # time, cell and count of the last click

    def handle(self, ev):
        ui, app = self.ui, self.ui.app
        if not app.term:
            self.picking = self.in_terminal = False
        if ev.release or ev.motion:
            if self.in_terminal:
                self.forward(ev)
                self.in_terminal = not ev.release
            elif self.picking:
                app.term.select(*self.cell(ev), extend=True)
                if ev.release:
                    self.picking = False
                    app.copy_selection()
            elif ev.release:
                self.anchor = None
            elif self.anchor is not None and not app.prompt:
                pos = self.position(ev.x, ev.y)
                if pos != app.buf.cur:
                    app.keymap.mouse_drag(self.anchor, pos)
            return
        area = self.area(ev.y)
        if ev.wheel:
            self.wheel(ev, area)
        elif area == "terminal":
            if app.mode != "terminal":
                app.handle("<f4>")
            self.in_terminal = self.forward(ev)
            if not self.in_terminal and ev.button == 0:
                self.picking = True
                app.term.select(*self.cell(ev))
        elif ev.button != 0:
            return
        elif area == "header":
            for i, (start, end) in enumerate(ui.tabs):
                if start <= ev.x < end:
                    app.handle(f"<f{i + 1}>")
        elif area == "divider":
            app.handle("<f4>")
        elif area == "footer":
            if app.mode == "nano":
                for y, start, end, key in ui.shortcuts:
                    if y == ev.y and start <= ev.x < end:
                        app.handle(key)
        elif area == "editor":
            self.click(ev)

    def area(self, y):
        rows, trows = self.ui.split()
        if y == 0:
            return "header"
        if y <= rows:
            return "editor"
        if trows and rows and y == rows + 1:
            return "divider"
        top = self.ui.terminal_top()
        return "terminal" if trows and top <= y < top + trows else "footer"

    def position(self, x, y):
        """Buffer position under a screen cell; past the edges scrolls when dragging."""
        from .view import layout, width
        b = self.ui.app.buf
        row = max(0, min(b.top + y - 1, len(b.lines) - 1))
        want = x - self.ui.gutter() + b.left
        cells, _ = layout(b.lines[row])
        for i, (col, s) in enumerate(cells):
            if want < col + width(s):
                return row, i
        return row, len(cells)

    def click(self, ev):
        app = self.ui.app
        if app.mode == "terminal":
            app.handle(f"<f{('nano', 'neovim', 'emacs').index(app.editor) + 1}>")
        if app.prompt:
            return
        now, cell = time.monotonic(), (ev.x, ev.y)
        when, where, count = self.last
        count = count % 3 + 1 if cell == where and now - when < DOUBLE_CLICK else 1
        self.last = (now, cell, count)
        app.msg = ""
        b, (r, c) = app.buf, self.position(ev.x, ev.y)
        line = b.lines[r]
        self.anchor = None
        if count == 3:
            app.keymap.mouse_select((r, 0), (r, len(line)), True)
        elif count == 2 and c < len(line):
            kind, start, end = char_class(line[c]), c, c
            while start and char_class(line[start - 1]) == kind:
                start -= 1
            while end < len(line) and char_class(line[end]) == kind:
                end += 1
            app.keymap.mouse_select((r, start), (r, end), False)
        else:
            app.keymap.mouse_click((r, c))
            self.anchor = (r, c)

    def wheel(self, ev, area):
        app = self.ui.app
        n = -WHEEL_ROWS if ev.button == 64 else WHEEL_ROWS if ev.button == 65 else 0
        if area == "terminal":
            term = app.term
            if self.forward(ev):
                pass
            elif term.screen.main is not None:      # e.g. less: scroll with arrow keys
                for _ in range(abs(n)):
                    term.send_key(*(("<up>", b"\x1b[A") if n < 0 else ("<down>", b"\x1b[B")))
            else:
                term.scroll(-n)
        elif area == "editor" and n and not app.prompt:
            app.keymap.scroll(n)

    def forward(self, ev):
        """Pass an event to the terminal program, if it asked for the mouse."""
        term = self.ui.app.term
        if not term or term.offset:
            return False
        y, x = self.cell(ev)
        return term.send_mouse(ev, x, y)

    def cell(self, ev):
        """(row, column) within the terminal panel."""
        s = self.ui.app.term.screen
        return (max(0, min(ev.y - self.ui.terminal_top(), s.lines - 1)),
                max(0, min(ev.x, s.columns - 1)))
