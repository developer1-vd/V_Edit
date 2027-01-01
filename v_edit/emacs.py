"""GNU Emacs key bindings."""
import os
import re

from .base import Abort, Direct


class Emacs(Direct):
    name = "emacs"
    autoindent = True
    CUT, COPY = "C-w", "M-w"
    cancel_keys = ("C-g",)

    def __init__(self, app):
        self.mark = self.yanked = None
        super().__init__(app)

    def status(self):
        b = self.buf
        return f"-UUU:{'**' if b.modified else '--'}-  {b.name}"

    def command(self):
        k = yield from self.key()
        arg = None
        if k == "C-u":
            digits = ""
            self.app.msg = "C-u-"
            k = yield from self.key()
            while k == "C-u" or (len(k) == 1 and k.isdigit()):
                if k != "C-u":
                    digits += k
                k = yield from self.key()
            arg = min(int(digits or 4), 10000)
        self.killed = False
        yanked, self.yanked = self.yanked, None
        b, version = self.buf, self.buf.state
        for _ in range(arg or 1):
            if k == "M-y":
                self.yank_pop(yanked)
            elif k == "<enter>" or not self.type_key(k):
                yield from self.dispatch(k)
        self._last_kill = self.killed
        if b is self.buf and b.state != version:
            self.anchor = None      # editing deactivates the region

    def mouse_drag(self, start, pos):
        super().mouse_drag(start, pos)
        self.mark = start

    def dispatch(self, k):
        self._typing = False
        if k in ("C-x", "<esc>", "M-g"):
            self.app.msg = {"<esc>": "ESC"}.get(k, k) + "-"
            k2 = yield from self.key()
            if k2 == "C-g":
                raise Abort("Quit")
            if k == "<esc>":
                k = "M-" + k2
                if len(k2) == 1 and self.type_key(k):
                    return
            else:
                k = k + " " + k2
            self.app.msg = ""
        fn = self.KEYS.get(k)
        if not fn:
            self.app.msg = f"{k} is undefined"
            return
        r = fn(self)
        if r is not None:
            yield from r

    def quit(self):
        raise Abort("Quit")

    # ---- movement -------------------------------------------------------------
    def to(self, p):
        self.buf.cur = p

    def jump(self, p):
        self.mark = self.buf.cur
        self.buf.cur = p

    def back_to_indent(self):
        line = self.buf.line
        self.to((self.buf.cur[0], len(line) - len(line.lstrip())))

    def goto_line(self):
        s = yield from self.ask("Goto line: ")
        if s and s.strip().isdigit():
            self.jump(self.buf.clamp((int(s) - 1, 0)))

    # ---- region and kill ring ---------------------------------------------------
    def set_mark(self):
        self.mark = self.anchor = self.buf.cur
        self.app.msg = "Mark set"

    def swap_mark(self):
        if self.mark is None:
            raise Abort("No mark set in this buffer")
        self.mark, self.buf.cur = self.buf.cur, self.buf.clamp(self.mark)
        self.anchor = self.mark

    def select_all(self):
        self.mark = self.anchor = self.buf.end()
        self.buf.cur = (0, 0)

    def region(self):
        if self.mark is None:
            raise Abort("The mark is not set now, so there is no region")
        m = self.buf.clamp(self.mark)
        return min(m, self.buf.cur), max(m, self.buf.cur)

    def kill_region(self):
        self.kill(*self.region())
        self.anchor = None

    def copy_region(self):
        self.app.copy(self.buf.get(*self.region()))
        self.anchor = None

    def kill_line(self):
        b = self.buf
        end = (b.cur[0], len(b.line))
        self.kill(b.cur, b.right_of(b.cur) if b.cur == end else end)

    def kill_word(self):
        self.kill(self.buf.cur, self.buf.fword(self.buf.cur))

    def back_kill_word(self):
        self.kill(self.buf.bword(self.buf.cur), self.buf.cur, before=True)

    def yank(self, i=-1):
        if i == -1:
            self.app.pull()
        if not self.app.clips:
            raise Abort("Kill ring is empty")
        start = self.buf.cur
        self.buf.insert(self.app.clips[i][0])
        self.mark, self.yanked = start, (start, i)

    def yank_pop(self, last):
        if not last:
            raise Abort("Previous command was not a yank")
        start, i = last
        self.buf.delete(start, self.buf.cur)
        self.yank(-1 if -i >= len(self.app.clips) else i - 1)

    # ---- editing ------------------------------------------------------------------
    def undo(self):
        self.app.msg = "Undo" if self.buf.undo() else "No further undo information"

    def redo(self):
        self.app.msg = "Redo" if self.buf.redo() else "No further redo information"

    def open_line(self):
        p = self.buf.cur
        self.buf.insert("\n")
        self.buf.cur = p

    def transpose(self):
        b = self.buf
        r, c = b.cur
        if c == len(b.line):
            c -= 1
        if c < 1:
            raise Abort("Beginning of line")
        b.cur = b.replace((r, c - 1), (r, c + 1), b.line[c] + b.line[c - 1])

    def case_word(self, fn):
        b = self.buf
        end = b.fword(b.cur)
        b.cur = b.replace(b.cur, end, fn(b.get(b.cur, end)))

    @staticmethod
    def capitalize(s):
        return re.sub(r"[^\W_]", lambda m: m.group().upper(), s.lower(), count=1)

    def tab(self):
        """Indent like the previous non-blank line, else insert one unit."""
        b = self.buf
        r, c = b.cur
        indent = len(b.line) - len(b.line.lstrip())
        prev = next((b.lines[i] for i in range(r - 1, -1, -1) if b.lines[i].strip()), "")
        want = prev[:len(prev) - len(prev.lstrip())]
        if c <= indent and len(want) > indent:
            b.replace((r, 0), (r, indent), want)
            b.cur = (r, len(want))
        else:
            b.insert(b.indent_unit())

    # ---- search ----------------------------------------------------------------------
    def isearch(self, back=False):
        app, b, origin, q, note = self.app, self.buf, self.buf.cur, "", ""
        at = origin     # start of the current match
        stack = []      # earlier states, for backspace
        try:
            while True:
                app.prompt = (note + "I-search" + (" backward" if back else "") + ": ", q, len(q))
                k = yield from self.key()
                if k == "C-g":
                    b.cur = origin
                    raise Abort("Quit")
                again = k in ("C-s", "C-r")
                if again:
                    back = k == "C-r"
                    if not q:
                        q = app.last_search
                        again = False
                elif k in ("<bs>", "C-h"):
                    if stack:
                        q, at, b.cur, note = stack.pop()
                        app.hl = self.literal(q) if q else None
                    continue
                elif len(k) == 1:
                    stack.append((q, at, b.cur, note))
                    q += k
                else:
                    if k != "<enter>":
                        self.queue.appendleft(k)
                    break
                if not q:
                    continue
                app.last_search = q
                app.hl = self.literal(q)
                # A failing search wraps when repeated, like emacs.
                hit = b.find(app.hl, at, back, inclusive=not again, wrap=note.startswith("Failing"))
                note = "" if hit else "Failing "
                if hit:
                    at = (hit[1], hit[0].start())
                    b.cur = at if back else (hit[1], hit[0].end())
            if b.cur != origin:
                self.mark = origin
        finally:
            app.prompt = app.hl = None

    def replace(self):
        old = yield from self.ask("Query replace: ", history="search")
        if old:
            new = yield from self.ask(f"Query replace {old} with: ", history="replace")
            if new is not None:
                yield from self.query_replace(self.literal(old), new, self.buf.cur)

    # ---- files, buffers ----------------------------------------------------------------
    def save_file(self):
        if self.buf.path:
            return (yield from self.save())
        return (yield from self.write_file())

    def write_file(self):
        path = yield from self.ask("Write file: ", self.start_dir(), files=True)
        if not path:
            return False
        return (yield from self.save(path))

    def start_dir(self):
        d = os.path.dirname(self.buf.path or "")
        return d + "/" if d and d != "/" else d

    def find_file(self):
        path = yield from self.ask("Find file: ", self.start_dir(), files=True)
        if path:
            self.app.open(path)

    def insert_a_file(self):
        path = yield from self.ask("Insert file: ", self.start_dir(), files=True)
        if path:
            self.buf.insert(self.insert_file(path))

    def switch_buffer(self):
        app = self.app
        other = app.buffers[app.index - 1].name
        name = yield from self.ask(f"Switch to buffer (default {other}): ")
        if name is None:
            return
        for i, x in enumerate(app.buffers):
            if x.name == (name or other):
                return app.select(i)
        app.msg = f"No buffer named {name}"

    def list_buffers(self):
        self.app.msg = "  ".join(x.name + ("*" if x.modified else "") for x in self.app.buffers)

    def kill_buffer(self):
        if self.buf.modified:
            k = yield from self.choose(f"Buffer {self.buf.name} modified; kill anyway? (y/n) ", "yn")
            if k != "y":
                return
        self.app.close_buffer(quit_last=False)

    def exit(self):
        app = self.app
        for i, x in enumerate(app.buffers):
            if x.modified:
                app.select(i)
                k = yield from self.choose(f"Save file {x.name}? (y/n, C-g cancels) ", "yn")
                if k is None or (k == "y" and not (yield from self.save_file())):
                    return
        app.quit = True

    def extended(self):
        name = yield from self.ask("M-x ", history="mx")
        if not name:
            return
        fn = self.COMMANDS.get(name)
        if not fn:
            raise Abort(f"[No match] {name}")
        r = fn(self)
        if r is not None:
            yield from r

    KEYS = {
        "C-g": quit,
        "C-f": lambda s: s.to(s.buf.right_of(s.buf.cur)), "C-b": lambda s: s.to(s.buf.left_of(s.buf.cur)),
        "C-n": lambda s: s.buf.move_vert(1), "C-p": lambda s: s.buf.move_vert(-1),
        "C-a": lambda s: s.to((s.buf.cur[0], 0)), "C-e": lambda s: s.to((s.buf.cur[0], len(s.buf.line))),
        "M-f": lambda s: s.to(s.buf.fword(s.buf.cur)), "M-b": lambda s: s.to(s.buf.bword(s.buf.cur)),
        "C-v": lambda s: s.page(1), "M-v": lambda s: s.page(-1), "M-m": back_to_indent,
        "M-<": lambda s: s.jump((0, 0)), "M->": lambda s: s.jump(s.buf.end()),
        "M-{": lambda s: s.to((s.buf.paragraph(s.buf.cur[0], -1), 0)),
        "M-}": lambda s: s.to((s.buf.paragraph(s.buf.cur[0], 1), 0)),
        "M-g g": goto_line, "M-g M-g": goto_line, "C-l": lambda s: s.app.center(),
        "C-d": Direct.delete_char, "C-k": kill_line, "M-d": kill_word,
        "M-<bs>": back_kill_word, "C-M-h": back_kill_word,
        "C-@": set_mark, "C-w": kill_region, "M-w": copy_region, "C-y": yank,
        "C-x C-x": swap_mark, "C-x h": select_all,
        "C-_": undo, "C-x u": undo, "M-_": redo, "C-M-_": redo,
        "C-o": open_line, "C-t": transpose, "<tab>": tab,
        "<enter>": lambda s: s.buf.newline(True), "C-j": lambda s: s.buf.newline(True),
        "M-u": lambda s: s.case_word(str.upper), "M-l": lambda s: s.case_word(str.lower),
        "M-c": lambda s: s.case_word(s.capitalize),
        "C-s": isearch, "C-r": lambda s: s.isearch(True), "M-%": replace,
        "C-x C-s": save_file, "C-x C-w": write_file, "C-x C-f": find_file, "C-x i": insert_a_file,
        "C-x b": switch_buffer, "C-x C-b": list_buffers, "C-x k": kill_buffer, "C-x C-c": exit,
        "C-x <left>": lambda s: s.app.cycle_buffer(-1), "C-x <right>": lambda s: s.app.cycle_buffer(1),
        "C-x o": lambda s: s.app.switch("terminal"),
        "M-x": extended, "<f10>": lambda s: s.app.show_help(),
    }
    COMMANDS = {
        "save-buffer": save_file, "write-file": write_file, "find-file": find_file,
        "kill-buffer": kill_buffer, "switch-to-buffer": switch_buffer, "goto-line": goto_line,
        "query-replace": replace, "undo": undo, "undo-redo": redo, "mark-whole-buffer": select_all,
        "display-line-numbers-mode": lambda s: s.app.toggle_numbers(),
        "xterm-mouse-mode": lambda s: s.app.toggle_mouse(),
        "select-enable-clipboard": lambda s: s.app.toggle_sysclip(),
        "font-lock-mode": lambda s: s.app.toggle_syntax(),
        "save-buffers-kill-terminal": exit, "help": lambda s: s.app.show_help(),
        "nano": lambda s: s.app.switch("nano"), "neovim": lambda s: s.app.switch("neovim"),
        **{n: lambda s: s.app.switch("terminal") for n in ("terminal", "shell", "term", "eshell")},
    }
