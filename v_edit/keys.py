"""Turns raw terminal bytes into named keys.

Names: "a", "C-a", "M-a", "C-M-a", "<up>", "C-<left>", "<enter>", "<f1>" ...
Each key is paired with its original bytes so terminal mode can forward them.
"""
import codecs
import re

_FINAL = dict(A="up", B="down", C="right", D="left", H="home", F="end",
              P="f1", Q="f2", R="f3", S="f4", Z="tab")
_TILDE = {1: "home", 2: "ins", 3: "del", 4: "end", 5: "pgup", 6: "pgdn", 7: "home", 8: "end",
          11: "f1", 12: "f2", 13: "f3", 14: "f4", 15: "f5", 17: "f6", 18: "f7", 19: "f8",
          20: "f9", 21: "f10", 23: "f11", 24: "f12"}
_SEQ = re.compile(rb"\x1b(?:\[\[([A-E])|O([A-Z])|\[([0-9;?<>=]*)[ -/]*([@-~]))")
_PARTIAL = re.compile(rb"\x1b(?:\[\[?|O|\[[0-9;?<>=]*[ -/]*)?\Z")
PASTE_START, PASTE_END = b"\x1b[200~", b"\x1b[201~"


class Paste(str):
    """A key event carrying bracketed-paste text."""


class Mouse(str):
    """A mouse event, with zero-based screen cell x, y."""

    def __new__(cls, code, x, y, release):
        self = super().__new__(cls, "<mouse>")
        self.code, self.x, self.y = code, x, y
        self.release = release
        self.motion = bool(code & 32)
        self.wheel = bool(code & 64)
        self.button = code & ~(4 | 8 | 16 | 32)     # without modifiers and motion
        return self


def plain(ch):
    """Key name for a single character."""
    o = ord(ch)
    if ch == "\r":
        return "<enter>"
    if ch == "\t":
        return "<tab>"
    if o == 127:
        return "<bs>"
    if o == 27:
        return "<esc>"
    if o < 32:
        return "C-" + chr(o + 64).lower()
    return ch


def _named(m):
    linux, ss3, params, final = (g.decode() if g is not None else None for g in m.groups())
    if linux:
        return f"<f{ord(linux) - 64}>"
    if ss3:
        return f"<{_FINAL[ss3]}>" if ss3 in _FINAL else None
    if params.startswith("<"):
        nums = params[1:].split(";")
        if final not in "Mm" or len(nums) != 3 or not all(n.isdigit() for n in nums):
            return None
        code, x, y = map(int, nums)
        return Mouse(code, x - 1, y - 1, final == "m")
    nums = [int(n) if n.isdigit() else 0 for n in params.split(";")]
    name = _TILDE.get(nums[0]) if final == "~" else _FINAL.get(final)
    if not name:
        return None
    mod = nums[1] - 1 if len(nums) > 1 and nums[1] else (1 if final == "Z" else 0)
    return ("C-" if mod & 4 else "") + ("M-" if mod & 2 else "") + ("S-" if mod & 1 else "") + f"<{name}>"


class Decoder:
    def __init__(self):
        self.data = b""

    @property
    def waiting(self):
        """An escape sequence may be incomplete; call flush() after a short pause."""
        return bool(self.data) and not self.data.startswith(PASTE_START)

    def flush(self):
        return self.feed(b"", final=True)

    def feed(self, new, final=False):
        self.data += new
        out = []
        while self.data:
            key, n = self._next(final)
            if n == 0:
                break
            raw, self.data = self.data[:n], self.data[n:]
            if key is not None:
                out.append((key, raw))
        return out

    def _next(self, final):
        d = self.data
        if d.startswith(PASTE_START):
            i = d.find(PASTE_END)
            if i < 0:
                return None, 0
            text = d[len(PASTE_START):i].decode("utf-8", "replace")
            return Paste(text.replace("\r\n", "\n").replace("\r", "\n")), i + len(PASTE_END)
        if d.startswith(b"\x1b[M"):     # old-style mouse report: three raw bytes follow
            if len(d) < 6:
                return None, len(d) if final else 0
            code, x, y = (c - 32 for c in d[3:6])
            release = code & 3 == 3 and code < 64
            return Mouse(code & ~3 if release else code, x - 1, y - 1, release), 6
        if d[0] == 27:
            m = _SEQ.match(d)
            if m:
                return _named(m), m.end()
            if _PARTIAL.match(d) and not final:
                return None, 0
            if len(d) == 1 or d[1] == 27:
                return "<esc>", 1
            ch, n = self._char(d[1:], final)
            if not n:
                return None, 0
            k = plain(ch)
            return ("C-M-" + k[2:] if len(k) > 2 and k.startswith("C-") else "M-" + k), n + 1
        ch, n = self._char(d, final)
        return (plain(ch), n) if n else (None, 0)

    @staticmethod
    def _char(d, final):
        size = 1 if d[0] < 0xC0 else 2 if d[0] < 0xE0 else 3 if d[0] < 0xF0 else 4
        if len(d) < size and not final:
            return None, 0
        try:
            return d[:size].decode("utf-8"), size
        except UnicodeDecodeError:
            return codecs.decode(d[:1], "latin-1"), 1


def encode(key):
    """Bytes a terminal would send for a named key; the reverse of Decoder."""
    m = re.fullmatch(r"((?:[CMS]-)*)(<\w+>|.)", key, re.S)
    if not m:
        return b""
    mods, base = m.groups()
    if base in _BYTES:
        out = _BYTES[base]
        if base == "<tab>" and "S-" in mods:
            out = b"\x1b[Z"
    elif len(base) > 1:
        bits = ("S-" in mods) + 2 * ("M-" in mods) + 4 * ("C-" in mods)
        final = next((c for c, n in _FINAL.items() if f"<{n}>" == base), None)
        if final:
            if bits:
                return f"\x1b[1;{bits + 1}{final}".encode()
            return (b"\x1bO" if final in "PQRS" else b"\x1b[") + final.encode()
        num = next((n for n, name in _TILDE.items() if f"<{name}>" == base), None)
        return f"\x1b[{num}{f';{bits + 1}' if bits else ''}~".encode() if num else b""
    elif "C-" in mods:
        out = bytes([ord(base.upper()) ^ 64]) if "@" <= base.upper() <= "_" else b""
    else:
        out = base.encode("utf-8", "replace")
    return b"\x1b" + out if "M-" in mods and out else out


_BYTES = {"<enter>": b"\r", "<tab>": b"\t", "<bs>": b"\x7f", "<esc>": b"\x1b"}
