"""Neovim key bindings: normal, insert, visual and command-line modes."""
import os
import re

from .base import Abort, Keymap
from .keys import Paste

PAIRS = {"(": "()", ")": "()", "b": "()", "[": "[]", "]": "[]",
         "{": "{}", "}": "{}", "B": "{}", "<": "<>", ">": "<>"}
ALIAS = {"<left>": "h", "<right>": "l", "<up>": "k", "<down>": "j", "<home>": "0", "<end>": "$",
         "<bs>": "<bs>", "C-h": "<bs>", "C-n": "j", "C-p": "k", "C-j": "j", "<enter>": "+",
         "<del>": "x", "<pgdn>": "C-f", "<pgup>": "C-b", "C-<right>": "w", "C-<left>": "b", "<ins>": "i"}
KEYNAMES = {"esc": "<esc>", "cr": "<enter>", "enter": "<enter>", "bs": "<bs>", "tab": "<tab>"}


def to_regex(pat, smart=False):
    """Translate a vim ("magic") pattern to a compiled Python regex."""
    out, flags, i = [], 0, 0
    if pat.startswith("\\v"):       # very magic is close to Python syntax
        out, i = [pat[2:]], len(pat)
    while i < len(pat):
        ch = pat[i]
        if ch == "\\" and i + 1 < len(pat):
            i += 1
            e = pat[i]
            if e == "c":
                flags |= re.I
            elif e in "<>":
                out.append(r"\b")
            elif e in "()|+?{=":
                out.append("?" if e == "=" else e)
                if e == "{":        # \{1,3} or \{1,3\}
                    j = pat.find("}", i)
                    if j > 0:
                        out.append(pat[i + 1:j].rstrip("\\") + "}")
                        i = j
            else:
                out.append("\\" + e)
        elif ch in "()|+?{}":
            out.append("\\" + ch)
        else:
            out.append(ch)
        i += 1
    if smart and pat == pat.lower():
        flags |= re.I
    try:
        return re.compile("".join(out), flags)
    except re.error as e:
        raise Abort(f"E486: Invalid pattern: {e}")


class Vim(Keymap):
    name = "neovim"
    autoindent = True
    CUT, COPY = "d", "y"
    cancel_keys = ("<esc>", "C-c", "C-[")

    def __init__(self, app):
        self.state = "NORMAL"
        self.regs = {}
        self.macros = {}
        self.recording = None
        self.last_macro = None
        self.last_change = None     # keys of the last change, for `.`
        self.last_find = None       # (char, forward, till)
        self.search_back = False
        self.vstart = None
        self.last_visual = None
        self.replaying = False
        super().__init__(app)

    def reset(self):
        self.state = "NORMAL"
        self.vstart = None
        self.replaying = False
        self.log = None
        self.fix()

    def stop(self):
        super().stop()
        self.app.hl = None

    def feed(self, key):
        # Many terminals send a fast <esc> x as Alt-x; vim users mean both keys.
        if key.startswith("M-") and not isinstance(key, Paste):
            super().feed("<esc>")
            key = key[2:]
        super().feed(key)

    def fix(self):
        """Keep the cursor on a character, as normal mode requires."""
        b = self.buf
        r, c = b.clamp(b.cur)
        c = min(c, max(0, len(b.lines[r]) - 1))
        if (r, c) != b.cur:
            b.cur = (r, c)

    def key(self):
        k = yield from super().key()
        if self.recording and not self.queue and not self.replaying:
            self.macros[self.recording].append(k)
        if not self.queue:
            self.replaying = False
        return k

    def push(self, keys):
        """Queue keys to be processed next, as if typed."""
        if len(self.queue) + len(keys) > 200000:
            raise Abort("Too many queued keys (runaway macro?)")
        if keys:
            self.replaying = True
            self.queue.extendleft(reversed(keys))

    def status(self):
        s = {"NORMAL": "", "INSERT": "-- INSERT --"}.get(self.state, f"-- {self.state} --")
        return s + (f"  recording @{self.recording}" if self.recording else "")

    def selection(self):
        if self.vstart is None:
            return None
        a, b = sorted((self.buf.clamp(self.vstart), self.buf.cur))
        if self.state == "VISUAL LINE":
            return (a[0], 0), (b[0], len(self.buf.lines[b[0]])), True
        return a, (b[0], min(b[1] + 1, len(self.buf.lines[b[0]]))), False

    # ---- mouse -----------------------------------------------------------------
    def mouse_click(self, pos):
        if self.state == "INSERT":
            super().feed("<mouse>")     # like a cursor key: ends the undo step
            self.buf.cur = pos
            return
        if self.vstart is not None or self.log:     # visual, or a half-typed command
            super().feed("<esc>")
        self.buf.cur = pos
        self.fix()

    def mouse_drag(self, start, pos):
        if self.vstart is None:
            self._start_visual(start, "v")
        self.buf.cur = pos
        self.fix()

    def mouse_select(self, start, end, linewise):
        self._start_visual(start, "V" if linewise else "v")
        self.buf.cur = (end[0], max(start[1], end[1] - 1))
        self.fix()

    def _start_visual(self, start, key):
        if self.state != "NORMAL" or self.log:
            super().feed("<esc>")
        self.buf.cur = start
        self.fix()
        super().feed(key)

    # ---- registers -------------------------------------------------------------
    def store(self, reg, text, linewise):
        if reg == "_":
            return
        if reg and reg.isalpha():
            low = reg.lower()
            if reg != low and low in self.regs:
                old, was = self.regs[low]
                text, linewise = old + ("\n" if linewise and not was else "") + text, linewise or was
            self.regs[low] = (text, linewise)
        # Named registers stay inside the editor; "+ and "* always reach the system.
        system = True if reg in ("+", "*") else False if reg and reg.isalpha() else None
        self.app.copy(text, linewise, system)

    def fetch(self, reg):
        if reg and reg.isalpha():
            if reg.lower() not in self.regs:
                raise Abort(f"E353: Nothing in register {reg}")
            return self.regs[reg.lower()]
        return self.app.system_clip() if reg in ("+", "*") else self.app.clip

    # ---- normal mode --------------------------------------------------------------
    def count(self, k):
        """Parse an optional count starting at key k; returns (count, next key)."""
        n = ""
        while len(k) == 1 and not isinstance(k, Paste) and k in "0123456789" and (k != "0" or n):
            n += k
            k = yield from self.key()
        return (min(int(n), 99999) if n else None), k

    def command(self):
        self.log = []
        b = self.buf
        version = b.state
        k = yield from self.key()
        if isinstance(k, Paste):
            b.insert(str(k))
            b.commit()
            self.fix()
            return
        self.app.msg = ""
        reg = None
        n, k = yield from self.count(k)
        while k == '"':
            reg = yield from self.key()
            n2, k = yield from self.count((yield from self.key()))
            n = n2 or n
        # `log` holds the whole command by the time it finishes.
        log = self.log
        k = ALIAS.get(k, k)
        repeatable = yield from self.normal(k, n, reg)
        b.commit()
        if b is self.buf:
            if repeatable and b.state != version:
                self.last_change = log
            self.fix()

    def normal(self, k, n, reg):
        """Run one normal-mode command; returns True if `.` may repeat it."""
        b, app, c = self.buf, self.app, n or 1
        r, col = b.cur
        if k in ("<esc>", "C-c"):
            return False
        if k in ("d", "c", "y", ">", "<", "=") or k == "g":
            k2 = yield from self.key()
            if k == "g":
                if k2 in ("u", "U", "~"):
                    return (yield from self.operator("g" + k2, (yield from self.key()), c, n, reg))
                return (yield from self.g_command(k2, n))
            return (yield from self.operator(k, k2, c, n, reg))
        m = yield from self.motion(k, n)
        if m:
            b.cur = m[0]
            if k == "$":
                b.stick_to_eol()
            return False
        if k in ("j", "k"):
            if (k == "j" and r == len(b.lines) - 1) or (k == "k" and r == 0):
                raise Abort
            b.move_vert(c if k == "j" else -c, on_char=True)
            return False

        short = {"D": ("d", "$"), "C": ("c", "$"), "Y": ("y", "$"), "S": ("c", "c")}
        if k in short:
            return (yield from self.operator(*short[k], c, n, reg))
        if k in ("x", "X", "s"):
            a = max(0, col - c) if k == "X" else col
            e = col if k == "X" else min(len(b.line), col + c)
            if a < e:
                self.store(reg, b.delete((r, a), (r, e)), False)
            if k == "s":
                yield from self.insert_mode()
            return True
        if k in ("i", "a", "I", "A", "o", "O"):
            line = b.line
            indent = line[:len(line) - len(line.lstrip())]
            if k == "a":
                b.cur = (r, min(len(line), col + 1))
            elif k == "I":
                b.cur = (r, len(indent))
            elif k == "A":
                b.cur = (r, len(line))
            elif k == "o":
                b.cur = (r, len(line))
                b.insert("\n" + indent)
            elif k == "O":
                b.replace((r, 0), (r, 0), indent + "\n")
                b.cur = (r, len(indent))
            yield from self.insert_mode(c, "\n" + indent if k in "oO" else "")
            return True
        if k == "r":
            ch = yield from self.key()
            if ch == "<esc>" or (len(ch) != 1 and ch not in ("<enter>", "<tab>")):
                return False
            if col + c > len(b.line):
                raise Abort
            if ch == "<enter>":
                b.cur = b.replace((r, col), (r, col + c), "\n")
            else:
                b.replace((r, col), (r, col + c), ("\t" if ch == "<tab>" else ch) * c)
                b.cur = (r, col + c - 1)
            return True
        if k == "~":
            e = min(len(b.line), col + c)
            b.replace((r, col), (r, e), b.line[col:e].swapcase())
            b.cur = (r, e)
            return True
        if k == "J":
            self.join(r, max(1, c - 1))
            return True
        if k in ("p", "P"):
            self.put(reg, k == "p", c)
            return True
        if k in ("u", "C-r"):
            for _ in range(c):
                if not (b.undo() if k == "u" else b.redo()):
                    app.msg = "Already at oldest change" if k == "u" else "Already at newest change"
                    break
            return False
        if k == ".":
            if self.last_change:
                self.push(self.last_change * c)
            return False
        if k in ("v", "V"):
            return (yield from self.visual("VISUAL" if k == "v" else "VISUAL LINE"))
        if k == ":":
            yield from self.command_line(f".,.+{c - 1}" if n else "")
            return False
        if k == "m":
            b.marks[(yield from self.key())] = b.cur
            return False
        if k == "q":
            if self.recording:
                self.macros[self.recording].pop()   # the closing q
                self.last_macro, self.recording = self.recording, None
            else:
                name = yield from self.key()
                if len(name) == 1 and name.isalnum():
                    self.recording = name.lower()
                    self.macros[self.recording] = []
            return False
        if k == "@":
            name = yield from self.key()
            name = self.last_macro if name == "@" else name
            if name not in self.macros or name == self.recording:
                raise Abort(f"No macro in register {name}")
            self.last_macro = name
            self.push(self.macros[name] * c)
            return False
        if k in ("C-d", "C-u", "C-f", "C-b"):
            size = app.height // 2 if k in ("C-d", "C-u") else app.height - 2
            b.move_vert(max(1, size) * c * (1 if k in ("C-d", "C-f") else -1), on_char=True)
            return False
        if k in ("C-e", "C-y"):
            self.scroll(c if k == "C-e" else -c)
            return False
        if k == "z":
            where = yield from self.key()
            if where in ("z", "t", "b", "<enter>", ".", "-"):
                off = {"z": app.height // 2, ".": app.height // 2, "b": app.height - 1, "-": app.height - 1}
                b.top = max(0, r - off.get(where, 0))
            return False
        if k == "Z":
            k2 = yield from self.key()
            if k2 in ("Z", "Q"):
                yield from self.ex("x" if k2 == "Z" else "q!")
            return False
        if k == "&":
            yield from self.ex("s")
            return True
        if k == "C-g":
            app.msg = f'"{b.name}" {len(b.lines)} lines, line {r + 1}'
        elif k == "<f10>":
            app.show_help()
        elif k not in ("C-l", "C-["):
            app.msg = f"Not mapped: {k}"
        return False

    def g_command(self, k, n):
        b = self.buf
        m = yield from self.g_motion(k, n)
        if m:
            b.cur = m[0]
        elif k == "v" and self.last_visual:
            state, start, end = self.last_visual
            b.cur = b.clamp(end)
            return (yield from self.visual(state, b.clamp(start)))
        elif k == "J":
            self.join(b.cur[0], max(1, (n or 1) - 1), sep=False)
            return True
        return False

    def join(self, r, times, sep=True):
        b = self.buf
        if r + 1 >= len(b.lines):
            raise Abort
        for _ in range(min(times, len(b.lines) - 1 - r)):
            line, nxt = b.lines[r], b.lines[r + 1]
            if not sep:
                b.replace((r, len(line)), (r + 1, 0), "")
                b.cur = (r, len(line))
                continue
            body = nxt.lstrip()
            keep = len(line.rstrip()) if not body else len(line)
            gap = " " if body and line and not line[-1].isspace() and not body.startswith(")") else ""
            b.replace((r, keep), (r + 1, len(nxt) - len(body)), gap)
            b.cur = (r, keep)

    def put(self, reg, after, count):
        b = self.buf
        text, linewise = self.fetch(reg)
        if not text:
            return
        text = text * count
        r, c = b.cur
        if linewise:
            if after:
                b.replace((r, len(b.line)), (r, len(b.line)), "\n" + text[:-1])
                r += 1
            else:
                b.replace((r, 0), (r, 0), text)
            b.cur = (r, len(b.lines[r]) - len(b.lines[r].lstrip()))
        else:
            c = min(len(b.line), c + 1) if after else c
            end = b.replace((r, c), (r, c), text)
            b.cur = (r, c) if "\n" in text else b.left_of(end)

    # ---- motions -----------------------------------------------------------------------
    def motion(self, k, n, op=None):
        """Resolve a motion key to (target, kind); None if k is not a motion.

        kind: "ex" exclusive, "in" inclusive, "line" linewise."""
        b, c = self.buf, n or 1
        r, col = p = b.cur
        last = len(b.lines) - 1

        def bol(row):
            row = max(0, min(row, last))
            return row, len(b.lines[row]) - len(b.lines[row].lstrip())

        if k == "h":
            return (r, max(0, col - c)), "ex"
        if k == "l":
            return (r, min(len(b.line), col + c)), "ex"
        if k in ("<bs>", " "):
            for _ in range(c):
                p = b.left_of(p) if k == "<bs>" else b.right_of(p)
            return p, "ex"
        if k == "0":
            return (r, 0), "ex"
        if k == "^":
            return bol(r), "ex"
        if k == "_":
            return bol(r + c - 1), "line"
        if k == "$":
            row = min(last, r + c - 1)
            return (row, len(b.lines[row])), "ex"
        if k in ("+", "-"):
            row = r + (c if k == "+" else -c)
            if not 0 <= row <= last:
                raise Abort
            return bol(row), "line"
        if k == "|":
            return (r, min(len(b.line), c - 1)), "ex"
        if k == "G":
            return self.same_col(last if n is None else c - 1), "line"
        if k == "g" and op:
            return (yield from self.g_motion((yield from self.key()), n))
        if k in ("w", "W"):
            for _ in range(c):
                before, p = p, b.word_next(p, k == "W")
            # An operator on a line's last word stops at the end of that line.
            if op and p[0] > before[0] and not b.lines[p[0]][:p[1]].strip():
                p = (before[0], len(b.lines[before[0]]))
            return p, "ex"
        if k in ("b", "B"):
            for _ in range(c):
                if p == (0, 0):
                    if b.cur == p:
                        raise Abort
                    break
                p = b.word_prev(p, k == "B")
            return p, "ex"
        if k in ("e", "E"):
            for _ in range(c):
                p = b.word_end(p, k == "E")
            return p, "in"
        if k in ("f", "F", "t", "T"):
            ch = yield from self.key()
            if len(ch) != 1:
                raise Abort
            self.last_find = (ch, k in "ft", k in "tT")
            return self.find_char(*self.last_find, c)
        if k in (";", ","):
            if not self.last_find:
                raise Abort
            ch, fwd, till = self.last_find
            return self.find_char(ch, fwd == (k == ";"), till, c, again=True)
        if k in ("{", "}"):
            for _ in range(c):
                r = b.paragraph(r, 1 if k == "}" else -1)
            return (r, len(b.lines[r]) if k == "}" and r == last else 0), "ex"
        if k == "%":
            return self.match_pair(), "in"
        if k in ("H", "M", "L"):
            bottom = min(last, b.top + self.app.height - 1)
            row = {"H": b.top + c - 1, "M": (b.top + bottom) // 2, "L": bottom - c + 1}[k]
            return self.same_col(max(b.top, min(row, bottom))), "line"
        if k in ("'", "`"):
            name = yield from self.key()
            if name not in b.marks:
                raise Abort("E20: Mark not set")
            q = b.clamp(b.marks[name])
            return (bol(q[0]), "line") if k == "'" else (q, "ex")
        if k in ("/", "?"):
            q = yield from self.search_prompt(k)
            if q is None:
                raise Abort
            self.search_back = k == "?"
            return self.search(q, self.search_back, c), "ex"
        if k in ("n", "N"):
            return self.search(self.app.last_search, self.search_back != (k == "N"), c), "ex"
        if k in ("*", "#"):
            m = next((m for m in re.finditer(r"\w+", b.line) if m.end() > col), None)
            if not m:
                raise Abort("E348: No string under cursor")
            self.search_back = k == "#"
            q = f"\\<{m.group()}\\>"
            return self.search(q, self.search_back, c, start=(r, m.start())), "ex"
        return None

    def same_col(self, row):
        """Neovim defaults to 'nostartofline': line jumps keep the column."""
        return self.buf.clamp((row, self.buf.goal))

    def g_motion(self, k, n):
        b = self.buf
        if k == "g":
            return self.same_col((n or 1) - 1), "line"
        if k == "_":
            return (b.cur[0], max(0, len(b.line.rstrip()) - 1)), "in"
        if k in ("e", "E"):
            p = b.cur
            if p == (0, 0):
                raise Abort
            for _ in range(n or 1):
                p = self.back_end(p, k == "E")
            return p, "in"
        return None
        yield   # makes this a generator, like motion()

    def back_end(self, p, big):
        """End of the previous word (vim `ge`)."""
        b = self.buf
        q = p
        while q != (0, 0):
            q = b.left_of(q)
            if q[1] < len(b.lines[q[0]]) and not b.lines[q[0]][q[1]].isspace() \
                    and b.word_end(b.left_of(q) if q[1] else (q[0], -1), big) == q:
                return q
        return q

    def find_char(self, ch, fwd, till, n, again=False):
        line, (r, col) = self.buf.line, self.buf.cur
        i = col
        if again and till:      # `;` after `t` must not stick in place
            i += 1 if fwd else -1
        for _ in range(n):
            i = line.find(ch, i + 1) if fwd else (line.rfind(ch, 0, i) if i > 0 else -1)
            if i < 0:
                raise Abort
        if till:
            i += -1 if fwd else 1
        return (r, i), "in" if fwd else "ex"

    def match_pair(self):
        b = self.buf
        r, col = b.cur
        m = re.search(r"[()\[\]{}]", b.line[col:])
        if not m:
            raise Abort
        ch = m.group()
        fwd = ch in "([{"
        other = "()[]{}"["()[]{}".index(ch) + (1 if fwd else -1)]
        p = self.scan((r, col + m.start()), ch, other, fwd)
        if not p:
            raise Abort
        return p

    def scan(self, p, same, other, fwd, depth=0):
        """Walk from p until `other` balances `same`."""
        b = self.buf
        r, c = p
        while 0 <= r < len(b.lines):
            line = b.lines[r]
            while 0 <= c < len(line):
                if line[c] == same:
                    depth += 1
                elif line[c] == other:
                    depth -= 1
                    if depth == 0:
                        return r, c
                c += 1 if fwd else -1
            r += 1 if fwd else -1
            c = 0 if fwd else (len(b.lines[r]) - 1 if r >= 0 else 0)
        return None

    # ---- search ------------------------------------------------------------------------
    def search_prompt(self, k):
        b, origin, top = self.buf, self.buf.cur, self.buf.top

        def preview(text):      # incsearch
            b.cur, b.top, self.app.hl = origin, top, None
            try:
                if text:
                    b.cur = self.search(text, k == "?", 1, remember=False)
            except Abort:
                pass

        q = yield from self.ask(k, history="search", on_change=preview)
        b.cur, b.top = origin, top
        if q is None:
            self.app.hl = None
        return q if q != "" else self.app.last_search

    def search(self, pat, back, n, remember=True, start=None):
        if not pat:
            raise Abort("E35: No previous regular expression")
        b, p = self.buf, start or self.buf.cur
        rx = self.app.hl = to_regex(pat)
        if remember:
            self.app.last_search = pat
        for _ in range(n):
            hit = b.find(rx, p, back)
            if not hit:
                raise Abort(f"E486: Pattern not found: {pat}")
            p = (hit[1], hit[0].start())
            if hit[2] and remember:
                self.app.msg = "search hit " + ("TOP, continuing at BOTTOM" if back else "BOTTOM, continuing at TOP")
        return p

    # ---- operators -----------------------------------------------------------------------
    def operator(self, op, k, c, n, reg):
        b = self.buf
        n2, k = yield from self.count(k)
        if n2:
            n = c = c * n2
        k = ALIAS.get(k, k)
        r, col = b.cur
        if k == op or (len(op) == 2 and k == op[1]):            # dd, cc, gUU ...
            a, e, kind = b.cur, (min(len(b.lines) - 1, r + c - 1), 0), "line"
        elif k in ("j", "k"):
            row = r + (c if k == "j" else -c)
            if not 0 <= row < len(b.lines):
                raise Abort
            a, e, kind = b.cur, (row, col), "line"
        elif k in ("i", "a"):
            a, e, kind = self.text_object(k == "a", (yield from self.key()), c)
        else:
            if op == "c" and k in ("w", "W") and col < len(b.line) and not b.line[col].isspace():
                # cw changes to the end of the word, even from its last letter
                a, p = b.cur, (r, col - 1)
                for _ in range(c):
                    p = b.word_end(p, k == "W")
                e, kind = p, "in"
            else:
                m = yield from self.motion(k, n, op)
                if not m:
                    raise Abort
                a, (e, kind) = b.cur, m
                # vim's ":help exclusive": don't swallow the last line break
                if kind == "ex" and e[1] == 0 and e[0] > a[0]:
                    e = (e[0] - 1, len(b.lines[e[0] - 1]))
                    if not b.line[:a[1]].strip():
                        kind = "line"
        a, e = min(a, e), max(a, e)
        if kind == "in":
            e = (e[0], min(len(b.lines[e[0]]), e[1] + 1))
        yield from self.apply(op, a, e, kind == "line", reg)
        return op != "y"

    def apply(self, op, a, e, linewise, reg=None):
        """Apply an operator to a..e (end exclusive; whole rows if linewise)."""
        b = self.buf
        r1, r2 = a[0], e[0]
        if op in (">", "<", "="):
            if not linewise and e[1] == 0 and r2 > r1:
                r2 -= 1
            if op == "=":
                raise Abort("= is not supported")
            b.shift(r1, r2, 1 if op == ">" else -1)
            b.cur = (r1, 0)
            return
        if linewise:
            a, e = (r1, 0), (r2, len(b.lines[r2]))
        text = b.get(a, e)
        if op[0] == "g":
            fn = {"gu": str.lower, "gU": str.upper, "g~": str.swapcase}[op]
            b.replace(a, e, fn(text))
            b.cur = a
            return
        self.store(reg, text + ("\n" if linewise else ""), linewise)
        if op == "y":
            b.cur = b.clamp((r1, b.cur[1])) if linewise else a
            return
        if op == "c":
            if linewise:
                indent = len(b.lines[r1]) - len(b.lines[r1].lstrip())
                a = (r1, indent)
            b.delete(a, e)
            yield from self.insert_mode()
            return
        if linewise:
            col = b.cur[1]
            if r2 + 1 < len(b.lines):
                b.delete((r1, 0), (r2 + 1, 0))
            elif r1 > 0:
                b.delete((r1 - 1, len(b.lines[r1 - 1])), e)
            else:
                b.delete(a, e)
            b.cur = b.clamp((min(r1, len(b.lines) - 1), col))
        else:
            b.delete(a, e)

    def text_object(self, around, k, n=1):
        b = self.buf
        r, col = b.cur
        line = b.line
        if k in ("w", "W"):
            if not line:
                return (r, 0), (r, 0), "ex"
            runs = [(m.start(), m.end()) for m in
                    re.finditer(r"\s+|\S+" if k == "W" else r"\s+|\w+|[^\w\s]+", line)]
            i = next(i for i, x in enumerate(runs) if x[1] > min(col, len(line) - 1))
            blank = lambda j: 0 <= j < len(runs) and line[runs[j][0]].isspace()
            j = min(len(runs) - 1, i + (2 * n - 1 if around else n - 1))
            if around and not blank(i) and not blank(j):
                # No blank after the word: take the one before it instead.
                j = i + 2 * (n - 1) if i + 2 * (n - 1) < len(runs) else len(runs) - 1
                i -= blank(i - 1)
            return (r, runs[i][0]), (r, runs[j][1]), "ex"
        if k == "p":
            blank = lambda q: not b.lines[q].strip()
            r1 = r2 = r
            last = len(b.lines) - 1
            while r1 > 0 and blank(r1 - 1) == blank(r):
                r1 -= 1
            while r2 < last and blank(r2 + 1) == blank(r):
                r2 += 1
            if around and r2 < last:
                kind = blank(r2 + 1)
                while r2 < last and blank(r2 + 1) == kind:
                    r2 += 1
            return (r1, 0), (r2, 0), "line"
        if k in ('"', "'", "`"):
            at = [i for i, ch in enumerate(line) if ch == k and line[i - 1:i] != "\\"]
            for i, j in zip(at[::2], at[1::2]):
                if col <= j:
                    if around:
                        j2 = j + 1
                        while j2 < len(line) and line[j2].isspace():
                            j2 += 1
                        return (r, i), (r, j2), "ex"
                    return (r, i + 1), (r, j), "ex"
            raise Abort
        if k in PAIRS:
            o, x = PAIRS[k]
            start = b.cur
            if col < len(line) and line[col] == o:
                a = start
            else:
                p = b.left_of(start) if col < len(line) and line[col] == x else start
                a = self.scan(p, x, o, False, depth=1)
            for _ in range(n - 1):
                a = a and self.scan(b.left_of(a), x, o, False, depth=1)
            e = a and self.scan(a, o, x, True)
            if not e:
                raise Abort
            if around:
                return a, (e[0], e[1] + 1), "ex"
            a = (a[0], a[1] + 1)
            if a[0] + 1 < e[0] and a[1] == len(b.lines[a[0]]) and not b.lines[e[0]][:e[1]].strip():
                return (a[0] + 1, 0), (e[0] - 1, 0), "line"
            return a, e, "ex"
        raise Abort

    # ---- insert mode ---------------------------------------------------------------------
    def insert_mode(self, count=1, sep=""):
        b = self.buf
        self.state = "INSERT"
        typed = []
        while True:
            k = yield from self.key()
            if k in ("<esc>", "C-c", "C-["):
                break
            r, c = b.cur
            if isinstance(k, Paste) or len(k) == 1:
                b.insert(str(k))
                typed.append(str(k))
            elif k in ("<enter>", "C-j"):
                b.newline(True)
                typed.append("\n")
            elif k == "<tab>":
                b.insert("\t" if b.indent_unit() == "\t" else " " * (4 - c % 4))
                typed.append("\t")
            elif k in ("<bs>", "C-h"):
                self.backspace()
                typed[-1:] = []
            elif k == "<del>":
                self.delete_char()
            elif k == "C-w":
                a = b.word_prev(b.cur) if b.line[:c].strip() else ((r, 0) if c else b.left_of(b.cur))
                b.delete(max(a, (r, 0)) if c else a, b.cur)
            elif k == "C-u":
                b.delete((r, 0), b.cur)
            elif k == "C-r":
                b.insert(self.fetch((yield from self.key()))[0])
            elif k in ("C-t", "C-d"):
                size = len(b.line)
                b.shift(r, r, 1 if k == "C-t" else -1)
                b.cur = (r, max(0, c + len(b.line) - size))
            else:       # cursor keys end the undo step
                b.commit()
                typed, count = [], 1
                if k == "<left>":
                    b.cur = (r, max(0, c - 1))
                elif k == "<right>":
                    b.cur = (r, min(len(b.line), c + 1))
                elif k in ("<up>", "<down>"):
                    b.move_vert(1 if k == "<down>" else -1)
                elif k == "<home>":
                    b.cur = (r, 0)
                elif k == "<end>":
                    b.cur = (r, len(b.line))
                elif k in ("<pgup>", "<pgdn>"):
                    self.page(1 if k == "<pgdn>" else -1)
                elif k == "C-<left>":
                    b.cur = b.word_prev(b.cur)
                elif k == "C-<right>":
                    b.cur = b.word_next(b.cur)
        if count > 1 and typed:
            b.insert((sep + "".join(typed)) * (count - 1))
        self.state = "NORMAL"
        if b.cur[1]:
            b.cur = (b.cur[0], b.cur[1] - 1)

    # ---- visual mode ------------------------------------------------------------------------
    def visual(self, state, start=None):
        b, app = self.buf, self.app
        self.state, self.vstart = state, start or b.cur
        reg = None
        changed = False
        try:
            while True:
                n, k = yield from self.count((yield from self.key()))
                if isinstance(k, Paste):
                    a, e, _ = self.selection()
                    b.cur = b.replace(a, e, str(k))
                    return False
                k = ALIAS.get(k, k)
                if k in ("<esc>", "C-c", "C-["):
                    break
                if k in ("v", "V"):
                    want = "VISUAL" if k == "v" else "VISUAL LINE"
                    if self.state == want:
                        break
                    self.state = want
                    continue
                if k == '"':
                    reg = yield from self.key()
                    continue
                if k in ("o", "O"):
                    self.vstart, b.cur = b.cur, self.vstart
                    continue
                if k in ("j", "k"):
                    b.move_vert((n or 1) * (1 if k == "j" else -1), on_char=True)
                    continue
                if k in ("C-d", "C-u", "C-f", "C-b"):
                    b.move_vert((app.height // 2) * (1 if k in ("C-d", "C-f") else -1), on_char=True)
                    continue
                if k in ("i", "a"):
                    try:
                        a, e, kind = self.text_object(k == "a", (yield from self.key()), n or 1)
                    except Abort:
                        continue
                    self.vstart = a
                    b.cur = e if kind == "line" else (b.left_of(e) if e > a else a)
                    self.state = "VISUAL LINE" if kind == "line" else "VISUAL"
                    continue
                if k == "g":
                    k = "g" + (yield from self.key())
                    if k not in ("gu", "gU", "g~", "gJ"):
                        m = yield from self.g_motion(k[1:], n)
                        if m:
                            b.cur = m[0]
                        continue
                a, e, linewise = self.selection()
                if k in "xdycspP" and not linewise and b.cur[1] >= len(b.lines[e[0]]):
                    e = b.right_of(e)       # the selection includes the line break
                if k == ":":
                    self.remember()
                    self.vstart, self.state = None, "NORMAL"
                    yield from self.command_line("'<,'>")
                    return False
                if k in ("J", "gJ"):
                    self.join(a[0], max(1, e[0] - a[0]), sep=k == "J")
                    changed = True
                    break
                if k in ("p", "P"):
                    text, lw = self.fetch(reg)
                    if not text:
                        yield from self.apply("d", a, e, linewise)
                        changed = True
                        break
                    self.store(None, b.get(a, e) + ("\n" if linewise else ""), linewise)
                    if linewise:
                        text = text[:-1] if lw else text
                    elif lw:
                        text = "\n" + text
                    end = b.replace(a, e, text)
                    b.cur = a if linewise or lw or "\n" in text else b.left_of(end)
                    changed = True
                    break
                if k == "r":
                    ch = yield from self.key()
                    if len(ch) == 1:
                        b.replace(a, e, re.sub(r"[^\n]", lambda _: ch, b.get(a, e)))
                        b.cur = a
                        changed = True
                    break
                if k in ("D", "X", "Y", "S", "R", "C"):
                    linewise = True
                    k = {"X": "d", "S": "c", "R": "c"}.get(k, k.lower())
                op = {"x": "d", "s": "c", "~": "g~", "u": "gu", "U": "gU"}.get(k, k)
                if op in ("d", "c", "y", ">", "<", "=", "gu", "gU", "g~"):
                    self.remember()
                    self.vstart, self.state = None, "NORMAL"
                    if op in "<>":
                        linewise = True
                        for _ in range(n or 1):
                            yield from self.apply(op, a, e, True)
                    else:
                        yield from self.apply(op, a, e, linewise, reg)
                    return op != "y"
                try:
                    m = yield from self.motion(k, n)
                except Abort as err:
                    app.msg = str(err)
                    m = None
                if m:
                    r, c = m[0]
                    b.cur = (r, c if k == "$" else min(c, max(0, len(b.lines[r]) - 1)))
        finally:
            if self.vstart is not None:
                self.remember()
            self.vstart, self.state = None, "NORMAL"
        return changed

    def remember(self):
        a, e, _ = self.selection()
        self.buf.marks["<"], self.buf.marks[">"] = a, e
        self.last_visual = (self.state, self.vstart, self.buf.cur)

    # ---- command line ----------------------------------------------------------------------------
    def command_line(self, text=""):
        cmd = yield from self.ask(":", text, history="ex", files=True)
        if cmd and cmd.strip():
            yield from self.ex(cmd.strip())

    def address(self, s):
        """Parse one line address; returns (row or None, rest)."""
        b = self.buf
        m = re.match(r"(\d+|\.|\$|'(.))?((?:\s*[+-]\d*)*)", s)
        base, mark, offs = m.group(1), m.group(2), m.group(3)
        if base is None and not offs:
            return None, s
        if base and base.isdigit():
            row = int(base) - 1
        elif base == "$":
            row = len(b.lines) - 1
        elif mark:
            if mark not in b.marks:
                raise Abort("E20: Mark not set")
            row = b.marks[mark][0]
        else:
            row = b.cur[0]
        for sign, num in re.findall(r"([+-])(\d*)", offs):
            row += int(num or 1) * (1 if sign == "+" else -1)
        return row, s[m.end():]

    def ex(self, cmd):
        app, b = self.app, self.buf
        cmd = cmd.lstrip(": ")
        r1 = r2 = None
        if cmd.startswith("%"):
            r1, r2, cmd = 0, len(b.lines) - 1, cmd[1:]
        else:
            r1, cmd = self.address(cmd)
            r2 = r1
            if cmd.startswith(","):
                r2, cmd = self.address(cmd[1:])
                r1 = b.cur[0] if r1 is None else r1
                r2 = b.cur[0] if r2 is None else r2
        ranged = r1 is not None
        last = len(b.lines) - 1
        if not ranged:
            r1 = r2 = b.cur[0]
        r1, r2 = sorted((max(0, min(r1, last)), max(0, min(r2, last))))
        cmd = cmd.strip()
        if not cmd:
            b.cur = b.clamp((r2, 0))
            return
        if cmd[0] == "!":
            app.run_in_terminal(cmd[1:].strip())
            return
        m = re.match(r"([a-zA-Z]+)(!?)\s*(.*)", cmd, re.S)
        if not m:
            raise Abort(f"E492: Not an editor command: {cmd}")
        name, bang, arg = m.group(1), bool(m.group(2)), m.group(3)
        if re.fullmatch(r"s|su|sub|substitute", name) or (
                name[0] == "s" and re.match(r"s([^\w\s\"|\\])", cmd)):
            yield from self.substitute(cmd[len(name) if name.startswith("su") else 1:].strip(), r1, r2)
        elif name in ("w", "write", "wq", "x", "xit", "exit", "wa", "wall", "wqa", "xa", "wqall", "up", "update"):
            if name in ("w", "write", "wq") or b.modified or arg:
                if name[-1] != "a" and "all" not in name and not (yield from self.save(arg, bang, rename=not b.path)):
                    return
            if name in ("wa", "wall", "wqa", "xa", "wqall"):
                back = app.index
                for i, x in enumerate(app.buffers):
                    if x.modified:
                        app.select(i)
                        if not (yield from self.save(None, bang)):
                            return
                app.select(back)
            if name[0] == "x" or "q" in name or name == "exit":
                self.quit(bang)
        elif name in ("q", "quit", "qa", "qall", "quita"):
            self.quit(bang)
        elif name in ("e", "edit"):
            if arg:
                app.open(arg)
            elif b.path and os.path.exists(b.path):
                if b.modified and not bang:
                    raise Abort("E37: No write since last change (add ! to override)")
                b.reload()
            else:
                raise Abort("E32: No file name")
        elif name == "enew":
            app.open(None)
        elif name in ("bn", "bnext", "bp", "bprev", "bprevious"):
            app.cycle_buffer(1 if name.startswith("bn") else -1)
        elif name in ("b", "buffer"):
            hits = [i for i, x in enumerate(app.buffers) if arg and (arg == str(i + 1) or arg in x.name)]
            if not hits:
                raise Abort(f"E94: No matching buffer for {arg}")
            app.select(hits[0])
        elif name in ("ls", "buffers", "files"):
            app.msg = "  ".join(f"{i + 1}{'%' if x is b else ''}{'+' if x.modified else ''} {x.name}"
                                for i, x in enumerate(app.buffers))
        elif name in ("bd", "bdelete"):
            if b.modified and not bang:
                raise Abort("E89: No write since last change (add ! to override)")
            app.close_buffer(quit_last=False)
        elif name in ("r", "read"):
            text = self.insert_file(arg)
            text = text[:-1] if text.endswith("\n") else text
            b.replace((r2, len(b.lines[r2])), (r2, len(b.lines[r2])), "\n" + text)
            b.cur = (r2 + 1, 0)
        elif name in ("d", "delete", "y", "yank"):
            yield from self.apply(name[0], (r1, 0), (r2, 0), True, arg or None)
        elif name in ("j", "join"):
            self.join(r1, max(1, r2 - r1))
        elif name in ("m", "move", "t", "co", "copy"):
            dest, rest = self.address(arg)
            if dest is None or not -1 <= dest <= last:
                raise Abort("E14: Invalid address")
            block = b.get((r1, 0), (r2, len(b.lines[r2])))
            if name in ("m", "move"):
                if r1 <= dest < r2:
                    raise Abort("E134: Cannot move a range of lines into itself")
                order = b.lines[:r1] + b.lines[r2 + 1:]
                at = dest + 1 - (r2 - r1 + 1 if dest >= r2 else 0)
            else:
                order, at = b.lines[:], dest + 1
            order[at:at] = block.split("\n")
            b.replace((0, 0), b.end(), "\n".join(order))
            b.cur = (at + r2 - r1, 0)
        elif name in ("normal", "norm"):
            keys = [KEYNAMES.get(t[1:-1].lower(), t) if len(t) > 1 else t
                    for t in re.findall(r"<\w+>|.", arg)]
            for r in reversed(range(r1, r2 + 1)) if ranged else [None]:
                self.push(([":", *str(r + 1), "<enter>", "0"] if r is not None else []) + keys + ["<esc>"])
        elif name in ("u", "undo"):
            b.undo()
        elif name in ("red", "redo"):
            b.redo()
        elif name in ("noh", "nohlsearch"):
            app.hl = None
        elif name in ("se", "set"):
            if arg in ("mouse=a", "mouse="):
                app.mouse = arg == "mouse=a"
            elif re.fullmatch(r"(clipboard|cb)=\w*", arg):
                app.sysclip = not arg.endswith("=")
            elif arg in ("nu", "number", "nonu", "nonumber", "nu!", "number!"):
                app.numbers = not app.numbers if arg.endswith("!") else not arg.startswith("no")
            else:
                raise Abort(f"E518: Unknown option: {arg}")
        elif name in ("sy", "syn", "syntax"):
            if arg not in ("on", "off", "enable"):
                raise Abort("Use :syntax on or :syntax off")
            app.syntax = arg != "off"
        elif name in ("nano", "emacs"):
            app.switch(name)
        elif name in ("te", "term", "terminal", "sh", "shell"):
            app.run_in_terminal(arg) if arg else app.switch("terminal")
        elif name in ("h", "help"):
            app.show_help()
        else:
            raise Abort(f"E492: Not an editor command: {cmd}")

    def quit(self, force):
        if not force:
            for i, x in enumerate(self.app.buffers):
                if x.modified:
                    self.app.select(i)
                    raise Abort(f"E37: No write since last change in {x.name} (add ! to override)")
        self.app.quit = True

    def substitute(self, spec, r1, r2):
        app, b = self.app, self.buf
        if spec:
            d, parts, cur, i = spec[0], [], "", 1
            while i < len(spec):
                if spec[i] == "\\" and i + 1 < len(spec):
                    cur += d if spec[i + 1] == d else spec[i:i + 2]
                    i += 2
                    continue
                if spec[i] == d and len(parts) < 2:
                    parts.append(cur)
                    cur = ""
                else:
                    cur += spec[i]
                i += 1
            parts = (parts + [cur, "", ""])[:3]
            app.last_sub = (parts[0] or app.last_search, parts[1], parts[2])
        if not app.last_sub:
            raise Abort("E35: No previous substitution")
        pat, rep, flags = app.last_sub
        if not pat:
            raise Abort("E35: No previous regular expression")
        app.last_search = pat
        rx = to_regex(pat + ("\\c" if "i" in flags else ""))

        def expand(m):
            def one(t):
                s = t.group()
                if s == "&" or s == "\\0":
                    return m.group()
                if s[1:].isdigit():
                    if int(s[1:]) > (rx.groups or 0):
                        raise Abort("E65: Illegal back reference")
                    return m.group(int(s[1:])) or ""
                return {"\\n": "\n", "\\r": "\n", "\\t": "\t"}.get(s, s[1:])
            return re.sub(r"\\.|&", one, rep)

        total, r, end = 0, r1, r2
        every, stop = "c" not in flags, False
        try:
            while r <= end and not stop:
                pos, first = 0, True
                while pos <= len(b.lines[r]) and (first or "g" in flags):
                    m = rx.search(b.lines[r], pos)
                    if not m:
                        break
                    first = False
                    k = "y"
                    if not every:
                        app.hl = rx
                        b.cur = (r, m.start())
                        k = yield from self.choose(f"replace with {expand(m)} (y/n/a/q/l)? ", "ynaql")
                        every = k == "a"
                    if k in (None, "q"):
                        stop = True
                        break
                    if k == "n":
                        pos = max(m.end(), m.start() + 1)
                        continue
                    e = b.replace((r, m.start()), (r, m.end()), expand(m))
                    total += 1
                    end += e[0] - r
                    r = e[0]
                    pos = e[1] + (1 if m.end() == m.start() else 0)
                    b.cur = (r, 0)
                    if k == "l":
                        stop = True
                        break
                r += 1
        finally:
            app.hl = None
        if not total and every and "e" not in flags:
            raise Abort(f"E486: Pattern not found: {pat}")
        if total:
            app.msg = f"{total} substitution{'' if total == 1 else 's'}"
