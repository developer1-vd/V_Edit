"""Syntax highlighting with Pygments.

Lexing always starts at the top of the file but runs in short time slices, so a
large file never blocks typing. Until the lexer catches up after an edit, the
old colours are kept and moved along with the text.
"""
import os
import re
import time

from pygments.lexers import get_lexer_by_name, get_lexer_for_filename
from pygments.token import Comment, Generic, Keyword, Name, Number, Operator, String, Token
from pygments.util import ClassNotFound

MAX_SIZE = 2_000_000    # characters; bigger files stay plain
MAX_LINE = 5_000        # e.g. minified code, which regex lexers handle badly

# Token type -> style name. The nearest listed ancestor of a token wins.
STYLES = {
    Comment: "comment", Comment.Preproc: "preproc", Comment.PreprocFile: "string",
    Keyword: "keyword", Keyword.Type: "type", Keyword.Constant: "constant",
    Operator.Word: "keyword", String: "string", String.Escape: "escape",
    String.Interpol: "escape", String.Doc: "comment", Number: "constant",
    Name.Function: "function", Name.Class: "type", Name.Builtin: "builtin",
    Name.Builtin.Pseudo: "builtin", Name.Exception: "type", Name.Decorator: "preproc",
    Name.Tag: "keyword", Name.Attribute: "function", Name.Constant: "constant",
    Name.Variable: "builtin", Name.Namespace: "type",
    Generic.Heading: "heading", Generic.Subheading: "heading",
    Generic.Strong: "strong", Generic.Emph: "emph",
    Generic.Deleted: "deleted", Generic.Inserted: "string",
}


def style_of(token):
    while token is not Token and token not in STYLES:
        token = token.parent
    return STYLES.get(token)


def find_lexer(path, first_line):
    """Choose a lexer from the file name, else from a #! line; None if unknown."""
    options = {"stripnl": False, "ensurenl": False}
    try:
        lexer = get_lexer_for_filename(os.path.basename(path or ""), **options)
    except ClassNotFound:
        m = re.match(r"#!\s*(?:\S*/env\s+(?:-\S+\s+)*)?(?:\S*/)?([a-z]+)", first_line)
        if not m:
            return None
        try:
            lexer = get_lexer_by_name({"node": "javascript"}.get(m.group(1), m.group(1)), **options)
        except ClassNotFound:
            return None
    return None if lexer.name == "Text only" else lexer


class Highlighter:
    """Keeps `rows[r]`, a list of (start, end, style) spans for each line."""

    def __init__(self, buf):
        self.buf = buf
        self.rows = [[] for _ in buf.lines]
        self.lexer = None
        self.dirty = True
        self._key = None
        self._job = None
        buf.on_splice = self.splice

    def splice(self, a, b, end):
        """The text between a and b was replaced by text that ends at `end`."""
        self.dirty = True
        if b[0] >= len(self.rows):
            return      # out of step; step() starts afresh
        head = [(s, min(e, a[1]), k) for s, e, k in self.rows[a[0]] if s < a[1]]
        move = end[1] - b[1]
        tail = [(max(s, b[1]) + move, e + move, k) for s, e, k in self.rows[b[0]] if e > b[1]]
        if a[0] == end[0]:
            # Typing inside a string or comment keeps its colour.
            if head and tail and head[-1][1] == a[1] and tail[0][0] == end[1] and head[-1][2] == tail[0][2]:
                tail[0] = (head.pop()[0], *tail[0][1:])
            new = [head + tail]
        else:
            new = [head] + [[] for _ in range(end[0] - a[0] - 1)] + [tail]
        self.rows[a[0]:b[0] + 1] = new

    @property
    def pending(self):
        renamed = self._key is not None and self._key[0] != self.buf.path
        return self.dirty or renamed or self._job is not None

    def step(self, seconds):
        """Work for at most about `seconds`; `pending` tells if more is left."""
        if self.dirty or self._key[0] != self.buf.path:
            self._start()
        if self._job is None:
            return
        deadline = time.monotonic() + seconds
        try:
            for _ in self._job:
                if time.monotonic() >= deadline:
                    return
        except Exception:       # a faulty lexer must never take the editor down
            pass
        self._job = None

    def _start(self):
        self.dirty, self._job = False, None
        lines = self.buf.lines
        key = (self.buf.path, lines[0][:200] if lines[0].startswith("#!") else "")
        if key != self._key:
            self._key, self.lexer = key, find_lexer(*key)
        fits = sum(map(len, lines)) <= MAX_SIZE and max(map(len, lines)) <= MAX_LINE
        if not self.lexer or not fits or len(self.rows) != len(lines):
            self.rows = [[] for _ in lines]
        if self.lexer and fits:
            self._job = self._lex("\n".join(lines) + "\n")

    def _lex(self, text):
        """Fill in rows from the top, yielding after every token."""
        rows, row, bol, spans, done = self.rows, 0, 0, [], 0
        for pos, token, value in self.lexer.get_tokens_unprocessed(text):
            if pos < done:      # nested lexers may repeat text
                continue
            done = pos + len(value)
            style = style_of(token)
            while pos < done:
                eol = text.find("\n", bol)
                if pos > eol:
                    if row >= len(rows):
                        return
                    rows[row] = spans
                    row, bol, spans = row + 1, eol + 1, []
                    continue
                stop = min(done, eol)
                if style and stop > pos:
                    if spans and spans[-1][1:] == (pos - bol, style):
                        spans[-1] = (spans[-1][0], stop - bol, style)
                    else:
                        spans.append((pos - bol, stop - bol, style))
                pos = stop + 1 if stop == eol else stop
            yield
        for r in range(row, len(rows)):
            rows[r] = spans if r == row else []
