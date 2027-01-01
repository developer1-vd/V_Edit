"""GNU nano key bindings."""
from .base import Direct
from .keys import Paste

HELP = [
    [("^G", "Help"), ("^O", "Write Out"), ("^W", "Where Is"), ("^K", "Cut"), ("^C", "Location"), ("M-U", "Undo"), ("M-A", "Set Mark")],
    [("^X", "Exit"), ("^R", "Read File"), ("^\\", "Replace"), ("^U", "Paste"), ("^_", "Go To"), ("M-E", "Redo"), ("M-6", "Copy")],
]


class Nano(Direct):
    name = "nano"
    CUT, COPY = "C-k", "M-6"

    def help_lines(self):
        return HELP

    def command(self):
        k = yield from self.key()
        if k == "<esc>":        # Esc then a key means Alt plus that key
            k = yield from self.key()
            if k == "<esc>":
                return
            k = k if isinstance(k, Paste) else "M-" + k
        app, b = self.app, self.buf
        app.hl = None
        self.killed = False
        if len(k) == 3 and k.startswith("M-"):
            k = k.lower().replace("m-", "M-", 1)
        if k == "<enter>" or len(k) == 1:
            self.anchor = None
        if not self.type_key(k):
            fn = self.KEYS.get(k)
            if fn:
                r = fn(self)
                if r is not None:
                    yield from r
            else:
                app.msg = f"Unbound key: {k}"
        self._last_kill = self.killed

    # ---- files ---------------------------------------------------------------
    def write_out(self):
        path = yield from self.ask("File Name to Write: ", self.buf.path or "", files=True)
        if path:
            return (yield from self.save(path))
        self.app.msg = "Cancelled"
        return False

    def quick_save(self):
        if self.buf.path:
            yield from self.save()
        else:
            yield from self.write_out()

    def exit(self):
        if self.buf.modified:
            k = yield from self.choose("Save modified buffer? (y/n, ^C cancels) ", "yn")
            if k is None or (k == "y" and not (yield from self.write_out())):
                return
        self.anchor = None
        self.app.close_buffer()

    def read_file(self):
        path = yield from self.ask("File to insert: ", files=True)
        if path:
            self.buf.insert(self.insert_file(path))

    # ---- search ----------------------------------------------------------------
    def where_is(self, back=False):
        last = self.app.last_search
        q = yield from self.ask("Search" + (" [Backwards]" if back else "") + (f" [{last}]" if last else "") + ": ",
                                history="search")
        if q is None:
            self.app.msg = "Cancelled"
            return
        self.app.last_search = q or last
        self.again(back)

    def again(self, back=False):
        app, b = self.app, self.buf
        if not app.last_search:
            app.msg = "No current search pattern"
            return
        app.hl = self.literal(app.last_search)
        hit = b.find(app.hl, b.cur, back)
        if not hit:
            app.msg = f'"{app.last_search}" not found'
            return
        b.cur = (hit[1], hit[0].start())
        if hit[2]:
            app.msg = "Search Wrapped"

    def replace(self):
        q = yield from self.ask("Search (to replace): ", history="search")
        if q:
            new = yield from self.ask("Replace with: ", history="replace")
            if new is not None:
                self.app.last_search = q
                yield from self.query_replace(self.literal(q), new, self.buf.cur)

    # ---- editing -----------------------------------------------------------------
    def cut(self):
        sel, b = self.selection(), self.buf
        if sel:
            self.kill(sel[0], sel[1])
            self.anchor = None
        else:
            r = b.cur[0]
            if r + 1 < len(b.lines):
                self.kill((r, 0), (r + 1, 0))
            elif b.line:
                self.kill((r, 0), (r, len(b.line)))
                self.app.amend(self.app.clips[-1][0] + "\n")
            if self.killed:     # whole lines, so vim's `p` treats them as such
                self.app.amend(self.app.clips[-1][0], True)

    def copy(self):
        sel, b = self.selection(), self.buf
        self.app.copy(b.get(sel[0], sel[1]) if sel else b.line + "\n", not sel)
        self.anchor = None

    def paste(self):
        self.buf.insert(self.app.clip[0])

    def mark(self):
        self.anchor = None if self.anchor else self.buf.cur
        self.app.msg = "Mark Set" if self.anchor else "Mark Unset"

    def indent(self, n):
        sel, b = self.selection(), self.buf
        r1, r2 = (sel[0][0], sel[1][0]) if sel else (b.cur[0], b.cur[0])
        b.shift(r1, r2, n)
        b.cur = b.clamp(b.cur)

    def undo(self):
        self.app.msg = "Undid action" if self.buf.undo() else "Nothing to undo"

    def redo(self):
        self.app.msg = "Redid action" if self.buf.redo() else "Nothing to redo"

    # ---- movement ----------------------------------------------------------------
    def goto(self):
        s = yield from self.ask("Enter line number, column number: ")
        if s:
            try:
                n = [int(x) for x in s.replace(",", " ").split()]
                self.buf.cur = self.buf.clamp((n[0] - 1, n[1] - 1 if len(n) > 1 else 0))
            except (ValueError, IndexError):
                self.app.msg = "Invalid line or column number"

    def location(self):
        r, c = self.buf.cur
        self.app.msg = f"line {r + 1}/{len(self.buf.lines)}, col {c + 1}/{len(self.buf.line) + 1}"

    def to(self, p):
        self.buf.cur = p

    def show_help(self):
        self.app.show_help()

    KEYS = {
        "C-g": show_help, "C-x": exit, "C-o": write_out, "C-s": quick_save, "C-r": read_file,
        "C-w": where_is, "C-q": lambda s: s.where_is(True), "C-\\": replace, "M-r": replace,
        "M-w": again, "M-q": lambda s: s.again(True),
        "C-k": cut, "C-u": paste, "M-6": copy, "M-^": copy, "M-a": mark, "C-^": mark,
        "M-u": undo, "M-e": redo, "M-}": lambda s: s.indent(1), "M-{": lambda s: s.indent(-1),
        "C-c": location, "C-_": goto, "M-g": goto,
        "<tab>": lambda s: s.buf.insert("\t"),
        "C-j": lambda s: s.buf.newline(),
        "C-d": Direct.delete_char,
        "C-f": lambda s: s.to(s.buf.right_of(s.buf.cur)), "C-b": lambda s: s.to(s.buf.left_of(s.buf.cur)),
        "C-p": lambda s: s.buf.move_vert(-1), "C-n": lambda s: s.buf.move_vert(1),
        "C-a": lambda s: s.to((s.buf.cur[0], 0)), "C-e": lambda s: s.to((s.buf.cur[0], len(s.buf.line))),
        "C-y": lambda s: s.page(-1), "C-v": lambda s: s.page(1),
        "M-\\": lambda s: s.to((0, 0)), "M-|": lambda s: s.to((0, 0)),
        "M-/": lambda s: s.to(s.buf.end()), "M-?": lambda s: s.to(s.buf.end()),
        "M- ": lambda s: s.to(s.buf.bword(s.buf.cur)), "C-@": lambda s: s.to(s.buf.fword(s.buf.cur)),
        "M-,": lambda s: s.app.cycle_buffer(-1), "M-<": lambda s: s.app.cycle_buffer(-1),
        "M-.": lambda s: s.app.cycle_buffer(1), "M->": lambda s: s.app.cycle_buffer(1),
        "M-n": lambda s: s.app.toggle_numbers(), "M-m": lambda s: s.app.toggle_mouse(),
        "M-y": lambda s: s.app.toggle_syntax(), "C-l": lambda s: s.app.center(),
    }
