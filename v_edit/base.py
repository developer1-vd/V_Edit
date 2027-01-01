"""Shared machinery for the editing modes.

A mode is a coroutine: `run()` loops over `k = yield from self.key()`. Commands
that need more keys (`d2w`, `C-x C-s`, a filename prompt) simply ask for them.
"""
import glob
import os
import re
from collections import deque

from .keys import Paste


class Abort(Exception):
    """Cancel the current command, optionally showing a message."""


class Keymap:
    name = ""
    autoindent = False
    CUT = COPY = ""     # keys that act on the selection
    cancel_keys = ("C-c", "C-g", "<esc>")

    def __init__(self, app):
        self.app = app
        self.queue = deque()    # keys to process before reading new ones
        self.log = None         # when a list, every consumed key is appended
        self.co = None
        self.start()

    # ---- lifecycle -----------------------------------------------------------
    def start(self):
        self.stop()
        self.queue.clear()
        self.reset()
        self.co = self._loop()
        next(self.co)

    def stop(self):
        if self.co:
            self.co.close()
            self.buf.commit()
        self.co = None

    def reset(self):
        """Return to the mode's idle state."""

    def feed(self, key):
        self.co.send(key)

    def _loop(self):
        while True:
            try:
                yield from self.command()
            except Abort as e:
                self.buf.commit()
                self.queue.clear()
                self.reset()
                if str(e):
                    self.app.msg = str(e)

    def key(self):
        k = self.queue.popleft() if self.queue else (yield)
        if self.log is not None:
            self.log.append(k)
        return k

    @property
    def buf(self):
        return self.app.buf

    def selection(self):
        """(start, end, linewise) of the highlighted region, end exclusive."""
        return None

    def status(self):
        return ""

    def help_lines(self):
        return []

    # ---- prompts ---------------------------------------------------------------
    def ask(self, prompt, text="", history=None, on_change=None, files=False):
        """Read a line in the message area. Returns None if cancelled."""
        app = self.app
        pos = len(text)
        hist = app.history.setdefault(history, []) if history else []
        at = len(hist)
        try:
            while True:
                app.prompt = (prompt, text, pos)
                k = yield from self.key()
                before = text
                if isinstance(k, Paste):
                    k = k.split("\n")[0]
                    text, pos = text[:pos] + k + text[pos:], pos + len(k)
                elif k in ("<enter>", "C-j"):
                    if text and history and hist[-1:] != [text]:
                        hist.append(text)
                    return text
                elif k in self.cancel_keys:
                    return None
                elif k in ("<bs>", "C-h"):
                    if not text and self.name == "neovim":
                        return None
                    if pos:
                        text, pos = text[:pos - 1] + text[pos:], pos - 1
                elif k in ("<del>", "C-d"):
                    text = text[:pos] + text[pos + 1:]
                elif k in ("<left>", "C-b"):
                    pos = max(0, pos - 1)
                elif k in ("<right>", "C-f"):
                    pos = min(len(text), pos + 1)
                elif k in ("<home>", "C-a"):
                    pos = 0
                elif k in ("<end>", "C-e"):
                    pos = len(text)
                elif k == "C-u":
                    text, pos = text[pos:], 0
                elif k == "C-k":
                    text = text[:pos]
                elif k == "C-w":
                    head = re.sub(r"\S+\s*$", "", text[:pos])
                    text, pos = head + text[pos:], len(head)
                elif k in ("<up>", "C-p", "<down>", "C-n") and hist:
                    at = max(0, min(len(hist), at + (-1 if k in ("<up>", "C-p") else 1)))
                    text = hist[at] if at < len(hist) else ""
                    pos = len(text)
                elif k == "<tab>" and files:
                    text = self._complete(text)
                    pos = len(text)
                elif len(k) == 1:
                    text, pos = text[:pos] + k + text[pos:], pos + 1
                if on_change and text != before:
                    on_change(text)
        finally:
            app.prompt = None

    def _complete(self, text):
        # In vim's ":e pa<tab>" only the last word is a path.
        head, sep, path = text.rpartition(" ") if self.name == "neovim" else ("", "", text)
        hits = sorted(glob.glob(glob.escape(os.path.expanduser(path)) + "*"))
        if not hits:
            return text
        if len(hits) == 1:
            path = hits[0] + ("/" if os.path.isdir(hits[0]) else "")
        else:
            path = os.path.commonprefix(hits)
            self.app.msg = "  ".join(os.path.basename(h) for h in hits[:20])
        return head + sep + path

    def choose(self, prompt, keys):
        """Ask for one of `keys`; returns None if cancelled."""
        try:
            while True:
                self.app.prompt = (prompt, "", 0)
                k = yield from self.key()
                if k.lower() in keys:
                    return k.lower()
                if k in self.cancel_keys:
                    return None
        finally:
            self.app.prompt = None

    # ---- shared actions ----------------------------------------------------------
    def save(self, path=None, force=False, rename=True):
        """Write the buffer; returns True on success."""
        b = self.buf
        path = os.path.expanduser(path) if path else b.path
        if not path:
            self.app.msg = "No file name"
            return False
        same = b.path and os.path.abspath(path) == os.path.abspath(b.path)
        if not force:
            ask = None
            if same and b.changed_on_disk():
                ask = f"{path} changed on disk since it was read. Overwrite? (y/n) "
            elif not same and os.path.exists(path):
                ask = f"{path} exists. Overwrite? (y/n) "
            if ask and (yield from self.choose(ask, "yn")) != "y":
                self.app.msg = "Not saved"
                return False
        try:
            b.save(path, rename)
        except OSError as e:
            self.app.msg = f"Error writing {path}: {e.strerror}"
            return False
        self.app.msg = f"Wrote {len(b.lines)} lines to {path}"
        return True

    def insert_file(self, path):
        try:
            with open(os.path.expanduser(path), "rb") as f:
                return f.read().decode("utf-8", "surrogateescape").replace("\r\n", "\n")
        except OSError as e:
            raise Abort(f"{path}: {e.strerror}")

    def backspace(self):
        b = self.buf
        if b.cur != (0, 0):
            b.delete(b.left_of(b.cur), b.cur)

    def delete_char(self):
        b = self.buf
        b.delete(b.cur, b.right_of(b.cur))

    def page(self, d):
        self.buf.move_vert(d * max(1, self.app.height - 2))

    # ---- mouse ---------------------------------------------------------------------
    def scroll(self, n):
        """Scroll the view n rows; the cursor moves only to stay visible."""
        b = self.buf
        b.top = max(0, min(b.top + n, len(b.lines) - 1))
        row = max(b.top, min(b.cur[0], b.top + self.app.height - 1))
        if row != b.cur[0]:
            b.commit()
            b.move_vert(row - b.cur[0], on_char=self.name == "neovim" and self.state != "INSERT")

    def mouse_click(self, pos):
        raise NotImplementedError

    def mouse_drag(self, start, pos):
        raise NotImplementedError

    def mouse_select(self, start, end, linewise):
        """Select start..end (end exclusive) after a double or triple click."""
        raise NotImplementedError

    def literal(self, text):
        """Compile a plain-text search; lower-case text ignores case."""
        return re.compile(re.escape(text), re.I if text == text.lower() else 0)


class Direct(Keymap):
    """Common ground for the modeless keymaps, nano and emacs."""

    def __init__(self, app):
        self.anchor = None
        self._typing = False
        self._last_kill = False
        super().__init__(app)

    def reset(self):
        self.anchor = None
        self.app.hl = None

    def selection(self):
        if self.anchor is None:
            return None
        a = self.buf.clamp(self.anchor)
        return min(a, self.buf.cur), max(a, self.buf.cur), False

    def mouse_click(self, pos):
        self.buf.commit()
        self._typing = self._last_kill = False
        self.anchor = None
        self.buf.cur = pos

    def mouse_drag(self, start, pos):
        self.anchor, self.buf.cur = start, pos

    def mouse_select(self, start, end, linewise):
        self.mouse_click(end)
        self.mouse_drag(start, self.buf.right_of(end) if linewise else end)

    def type_key(self, k):
        """Handle text-entry and arrow keys. Returns False if not ours."""
        b = self.buf
        if isinstance(k, Paste) or len(k) == 1:
            if not self._typing or isinstance(k, Paste) or k == " ":
                b.commit()
            b.insert(str(k))
            self._typing = not isinstance(k, Paste)
            return True
        self._typing = False
        b.commit()
        if k == "<enter>":
            b.newline(self.autoindent)
        elif k in ("<bs>", "C-h"):
            self.backspace()
        elif k == "<del>":
            self.delete_char()
        elif k == "<left>":
            b.cur = b.left_of(b.cur)
        elif k == "<right>":
            b.cur = b.right_of(b.cur)
        elif k == "<up>":
            b.move_vert(-1)
        elif k == "<down>":
            b.move_vert(1)
        elif k == "<home>":
            b.cur = (b.cur[0], 0)
        elif k == "<end>":
            b.cur = (b.cur[0], len(b.line))
        elif k == "<pgup>":
            self.page(-1)
        elif k == "<pgdn>":
            self.page(1)
        elif k in ("C-<left>", "M-<left>"):
            b.cur = b.bword(b.cur)
        elif k in ("C-<right>", "M-<right>"):
            b.cur = b.fword(b.cur)
        elif k == "C-<home>":
            b.cur = (0, 0)
        elif k == "C-<end>":
            b.cur = b.end()
        else:
            return False
        return True

    def kill(self, a, b, before=False):
        """Cut a..b to the clipboard; consecutive kills accumulate."""
        text = self.buf.delete(a, b)
        if self._last_kill and self.app.clips:
            old = self.app.clips[-1][0]
            self.app.amend(text + old if before else old + text)
        else:
            self.app.copy(text)
        self.killed = True

    def query_replace(self, rx, new, start):
        """Interactive replace shared by nano (^\\) and emacs (M-%)."""
        app, b, pos, count, every = self.app, self.buf, start, 0, False
        app.hl = rx
        try:
            while True:
                hit = b.find(rx, pos, inclusive=True, wrap=False)
                if not hit or hit[0].end() == hit[0].start():
                    break
                m, r, _ = hit
                b.cur = (r, m.start())
                k = "y"
                if not every:
                    k = yield from self.choose("Replace this instance? (y/n, a=all, q=quit) ", "yna!q ")
                if k in (None, "q"):
                    break
                every = every or k in ("a", "!")
                if k == "n":
                    pos = (r, m.end())
                else:
                    pos = b.replace((r, m.start()), (r, m.end()), new)
                    b.cur = pos
                    count += 1
        finally:
            app.hl = None
        app.msg = f"Replaced {count} occurrence{'' if count == 1 else 's'}"
