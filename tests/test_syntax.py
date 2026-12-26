import random
import time

import pytest

from v_edit.buffer import Buffer
from v_edit.syntax import MAX_LINE, Highlighter, find_lexer


def make(text, path="a.py"):
    b = Buffer()
    b.path, b.lines = path, text.split("\n")
    return b, Highlighter(b)


def finish(h):
    while h.pending:
        h.step(1)
    return h.rows


def styled(b, h):
    return [(b.lines[r][s:e], k) for r, spans in enumerate(h.rows) for s, e, k in spans]


def test_basic_and_multiline():
    b, h = make('def f():\n    """one\n\n    two"""\n    return 12  # hey')
    finish(h)
    got = styled(b, h)
    for item in [("def", "keyword"), ("f", "function"), ('    two"""', "comment"),
                 ("12", "constant"), ("# hey", "comment")]:
        assert item in got


@pytest.mark.parametrize("path,first,name", [
    ("x.py", "", "Python"), ("Makefile", "", "Makefile"), ("run", "#!/usr/bin/env python3", "Python"),
    ("run", "#!/bin/bash -e", "Bash"), ("run", "#!/usr/bin/env -S node --x", "JavaScript"),
    ("a.txt", "", None), ("noext", "", None), (None, "", None), ("run", "#!/bin/zzz", None),
])
def test_find_lexer(path, first, name):
    lexer = find_lexer(path, first)
    assert (lexer.name if lexer else None) == name


def test_colours_follow_edits_until_relexed():
    b, h = make("x = 'abc'\nreturn")
    finish(h)
    b.replace((0, 6), (0, 6), "ZZ")         # inside the string
    assert ("'aZZbc'", "string") in styled(b, h)
    b.replace((0, 0), (0, 0), "\n\n")
    assert ("'aZZbc'", "string") in styled(b, h) and ("return", "keyword") in styled(b, h)
    assert h.pending


def test_random_edits_end_up_same_as_fresh():
    rng = random.Random(1)
    b, h = make("def f(a):\n    '''doc\n    more'''\n    return [1, 'x']  # c\n\nclass A: pass")
    for _ in range(300):
        p, q = sorted(b.clamp((rng.randrange(len(b.lines)), rng.randrange(20))) for _ in "ab")
        if rng.random() < .7:
            q = p
        b.replace(p, q, rng.choice(["'''", "\n", "x", "#", "def ", "\n\n'", '"', "1 "]))
        if rng.random() < .2:
            b.commit()
            b.undo()
        h.step(0 if rng.random() < .5 else 1)
        assert len(h.rows) == len(b.lines)
    assert finish(h) == finish(make("\n".join(b.lines))[1])


def test_big_file_is_sliced_and_long_lines_skipped():
    b, h = make("x = [1, 'two', None]  # three\n" * 20000)
    start = time.monotonic()
    h.step(0.01)
    assert time.monotonic() - start < 0.5 and h.pending
    b, h = make("x = 1\n" + "y" * (MAX_LINE + 1))
    assert not any(finish(h))


def test_rename_and_direct_line_changes():
    b, h = make("return", "a.txt")
    assert not any(finish(h))
    b.path = "a.py"     # saved under a new name
    assert finish(h) == [[(0, 6, "keyword")]]
