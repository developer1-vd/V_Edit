"""Text storage, undo history and file I/O. Knows nothing about keys or screens.

Positions are (row, col) tuples. Every change goes through Buffer.replace(), so
all editing modes share a single undo history.
"""
import itertools
import os

_ids = itertools.count(1)


def char_class(ch, big=False):
    if ch.isspace():
        return 0
    if big or ch.isalnum() or ch == "_":
        return 1
    return 2


class Buffer:
    def __init__(self, path=None):
        self.path = path
        self.lines = [""]
        self.cur = (0, 0)
        self.top = 0        # first visible row
        self.left = 0       # first visible display column
        self.marks = {}
        self.crlf = False
        self.eol = True     # file ends with a newline
        self.was_empty = True
        self.stat = None
        self.on_splice = None   # called as f(a, b, new_end) after each change
        self._undo, self._redo = [], []
        self._group = None
        self.state = self.saved_state = 0
        self._goal, self._goal_at = 0, None
        if path and os.path.exists(path):
            self.lines = self._read()

    # ---- files -------------------------------------------------------------
    @property
    def name(self):
        return os.path.basename(self.path) if self.path else "[No Name]"

    @property
    def modified(self):
        return self.state != self.saved_state

    def _disk_stat(self, path=None):
        try:
            st = os.stat(path or self.path)
            return st.st_mtime_ns, st.st_size, st.st_ino
        except (OSError, TypeError):
            return None

    def _read(self):
        stat = self._disk_stat()
        with open(self.path, "rb") as f:
            text = f.read().decode("utf-8", "surrogateescape")
        n = text.count("\n")
        self.crlf = n > 0 and text.count("\r\n") == n
        if self.crlf:
            text = text.replace("\r\n", "\n")
        self.was_empty = not text
        self.eol = not text or text.endswith("\n")
        self.stat = stat
        return (text[:-1] if text.endswith("\n") else text).split("\n")

    def changed_on_disk(self):
        """True if another program wrote the file since we last read/saved it."""
        now = self._disk_stat()
        return now is not None and now != self.stat

    def reload(self):
        """Re-read the file as one undoable edit."""
        lines, cur = self._read(), self.cur
        self.commit()
        self.replace((0, 0), self.end(), "\n".join(lines))
        self.commit()
        self.saved_state = self.state
        self.cur = self.clamp(cur)

    def encoded(self):
        if self.was_empty and self.lines == [""]:
            return b""
        text = "\n".join(self.lines) + ("\n" if self.eol else "")
        if self.crlf:
            text = text.replace("\n", "\r\n")
        return text.encode("utf-8", "surrogateescape")

    def save(self, path=None, rename=True):
        """Write to path, which becomes this buffer's file unless rename is False."""
        data = self.encoded()
        path = path or self.path
        with open(path, "wb") as f:
            f.write(data)
        self.commit()
        if not rename and path != self.path:
            return
        self.path = path
        self.stat = self._disk_stat()
        self.saved_state = self.state

    # ---- text access ---------------------------------------------------------
    @property
    def line(self):
        return self.lines[self.cur[0]]

    def end(self):
        return len(self.lines) - 1, len(self.lines[-1])

    def clamp(self, p):
        r = max(0, min(p[0], len(self.lines) - 1))
        return r, max(0, min(p[1], len(self.lines[r])))

    def get(self, a, b):
        if a[0] == b[0]:
            return self.lines[a[0]][a[1]:b[1]]
        return "\n".join([self.lines[a[0]][a[1]:], *self.lines[a[0] + 1:b[0]],
                          self.lines[b[0]][:b[1]]])

    def _splice(self, a, b, text):
        new = text.split("\n")
        tail = self.lines[b[0]][b[1]:]
        end = (a[0] + len(new) - 1, len(new[-1]) + (a[1] if len(new) == 1 else 0))
        new[0] = self.lines[a[0]][:a[1]] + new[0]
        new[-1] += tail
        self.lines[a[0]:b[0] + 1] = new
        if self.on_splice:
            self.on_splice(a, b, end)
        return end

    def replace(self, a, b, text):
        """Replace the text between a and b; returns the end of the new text."""
        old = self.get(a, b)
        if old == text:
            return b
        if self._group is None:
            self._group = {"cur": self.cur, "before": self.state, "ops": []}
            self._redo.clear()
        self._group["ops"].append((a, old, text))
        self.state = next(_ids)
        return self._splice(a, b, text)

    def insert(self, text):
        self.cur = self.replace(self.cur, self.cur, text)

    def delete(self, a, b):
        text = self.get(a, b)
        self.replace(a, b, "")
        self.cur = a
        return text

    # ---- undo ----------------------------------------------------------------
    def commit(self):
        """Close the current undo step."""
        if self._group:
            self._group["after"] = self.state
            self._undo.append(self._group)
            self._group = None

    @staticmethod
    def _end_of(a, text):
        n = text.count("\n")
        return (a[0] + n, len(text) - text.rfind("\n") - 1) if n else (a[0], a[1] + len(text))

    def undo(self):
        self.commit()
        if not self._undo:
            return False
        g = self._undo.pop()
        for a, old, new in reversed(g["ops"]):
            self._splice(a, self._end_of(a, new), old)
        self.cur = self.clamp(g["cur"])
        self.state = g["before"]
        self._redo.append(g)
        return True

    def redo(self):
        self.commit()
        if not self._redo:
            return False
        g = self._redo.pop()
        for a, old, new in g["ops"]:
            self.cur = self._splice(a, self._end_of(a, old), new)
        self.state = g["after"]
        self._undo.append(g)
        return True

    # ---- movement --------------------------------------------------------------
    def left_of(self, p):
        r, c = p
        if c:
            return r, c - 1
        return (r - 1, len(self.lines[r - 1])) if r else p

    def right_of(self, p):
        r, c = p
        if c < len(self.lines[r]):
            return r, c + 1
        return (r + 1, 0) if r + 1 < len(self.lines) else p

    @property
    def goal(self):
        """Column that vertical movement aims for."""
        return self._goal if self._goal_at == self.cur else self.cur[1]

    def move_vert(self, n, on_char=False):
        """Move n rows, remembering the wanted column across short lines.

        on_char keeps the cursor on a character (vim normal mode)."""
        self._goal = self.goal
        r = max(0, min(self.cur[0] + n, len(self.lines) - 1))
        size = len(self.lines[r]) - (1 if on_char else 0)
        self.cur = self._goal_at = (r, max(0, min(self._goal, size)))

    def stick_to_eol(self):
        self._goal, self._goal_at = float("inf"), self.cur

    def word_next(self, p, big=False):
        """Start of the next word (vim `w`)."""
        r, c = p
        line = self.lines[r]
        if c < len(line):
            k = char_class(line[c], big)
            while k and c < len(line) and char_class(line[c], big) == k:
                c += 1
        while True:
            while c < len(line) and line[c].isspace():
                c += 1
            if c < len(line):
                return r, c
            if r + 1 >= len(self.lines):
                return r, len(line)
            r, c = r + 1, 0
            line = self.lines[r]
            if not line:
                return r, 0

    def word_end(self, p, big=False):
        """Last character of the current/next word (vim `e`)."""
        r, c = p[0], p[1] + 1
        while True:
            line = self.lines[r]
            while c < len(line) and line[c].isspace():
                c += 1
            if c < len(line):
                k = char_class(line[c], big)
                while c + 1 < len(line) and char_class(line[c + 1], big) == k:
                    c += 1
                return r, c
            if r + 1 >= len(self.lines):
                return r, max(0, len(line) - 1)
            r, c = r + 1, 0

    def word_prev(self, p, big=False):
        """Start of the current/previous word (vim `b`)."""
        r, c = p
        while True:
            line = self.lines[r]
            while c > 0 and line[c - 1].isspace():
                c -= 1
            if c > 0:
                k = char_class(line[c - 1], big)
                while c > 0 and char_class(line[c - 1], big) == k:
                    c -= 1
                return r, c
            if r == 0:
                return 0, 0
            r -= 1
            c = len(self.lines[r])
            if not c:
                return r, 0

    def _is_word(self, p):
        line = self.lines[p[0]]
        return p[1] < len(line) and char_class(line[p[1]]) == 1

    def fword(self, p):
        """End of the next alphanumeric word (emacs M-f)."""
        for want in (True, False):
            while p != self.end() and self._is_word(p) != want:
                p = self.right_of(p)
        return p

    def bword(self, p):
        """Start of the previous alphanumeric word (emacs M-b)."""
        for want in (True, False):
            while p != (0, 0) and self._is_word(self.left_of(p)) != want:
                p = self.left_of(p)
        return p

    def paragraph(self, r, d):
        """Next blank row in direction d, or the first/last row."""
        last = len(self.lines) - 1
        while 0 <= r <= last and not self.lines[r].strip():
            r += d
        while 0 <= r <= last and self.lines[r].strip():
            r += d
        return max(0, min(r, last))

    # ---- search ------------------------------------------------------------------
    def find(self, rx, start, back=False, inclusive=False, wrap=True):
        """Find a compiled regex (line by line). Returns (match, row, wrapped)."""
        n, (r0, c0) = len(self.lines), start
        for i in range(n + 1 if wrap else (r0 + 1 if back else n - r0)):
            r = (r0 - i if back else r0 + i) % n
            hits = [m for m in rx.finditer(self.lines[r])]
            if i == 0:
                hits = [m for m in hits if
                        (m.start() < c0 if back else m.start() > c0)
                        or (inclusive and m.start() == c0)]
            if hits:
                wrapped = i == n or (r > r0 if back else r < r0)
                return hits[-1 if back else 0], r, wrapped
        return None

    # ---- indentation ---------------------------------------------------------------
    def indent_unit(self):
        head = self.lines[:2000]
        if any(l.startswith("\t") for l in head):
            return "\t"
        if any(l.startswith("  ") for l in head) or (self.path or "").endswith((".py", ".yml", ".yaml")):
            return "    "
        return "\t"

    def newline(self, autoindent=False):
        r, c = self.cur
        head = self.lines[r][:c]
        if not autoindent:
            return self.insert("\n")
        indent = head[:len(head) - len(head.lstrip())]
        if head and not head.strip():       # don't leave trailing blanks behind
            self.delete((r, 0), (r, c))
        self.insert("\n" + indent)

    def shift(self, r1, r2, n=1):
        """Indent (n > 0) or unindent (n < 0) rows r1..r2."""
        unit = self.indent_unit()
        for r in range(r1, r2 + 1):
            line = self.lines[r]
            if n > 0 and line:
                self.replace((r, 0), (r, 0), unit * n)
            for _ in range(-n):
                line = self.lines[r]
                cut = 1 if line.startswith("\t") else min(4, len(line) - len(line.lstrip(" ")))
                self.replace((r, 0), (r, cut), "")
