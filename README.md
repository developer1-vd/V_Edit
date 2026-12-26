# V_Edit

A terminal text editor with four modes you can switch between at any moment:
**nano**, **neovim**, **emacs** and **terminal**.

There is one open file underneath, so the text, cursor, undo history, clipboard
and last search all carry over. Cut a line with nano's `^K`, press `F2`, and
paste it with vim's `p`.

## Install

Needs Python 3.9+ on Linux or macOS.

```bash
pip install .
```

```bash
v_edit notes.txt
```

To run it without installing: `pip install pyte pygments`, then `python3 -m v_edit notes.txt`.

Choose the starting mode with `-m neovim`, or set `V_EDIT_MODE=neovim`.

## Switching modes

| Key            | Mode                                                             |
|----------------|------------------------------------------------------------------|
| `F1` / `Alt-1` | nano                                                             |
| `F2` / `Alt-2` | neovim                                                           |
| `F3` / `Alt-3` | emacs                                                            |
| `F4` / `Alt-4` | terminal: your shell, below the file. Press again to hide it     |
| `F5`           | zoom the terminal to full height, and back                       |

Commands work too: `:nano`, `:emacs` and `:term` in neovim mode, or `M-x nano`,
`M-x neovim` and `M-x shell` in emacs mode.

The shell keeps running while hidden. If something you run there changes an open
file, V_Edit reloads it when you return to the editor (or warns you if you have
unsaved edits).

## What each mode supports

The three editing modes are V_Edit's own implementations of each editor's keys.
They don't run the real programs, so your `init.lua`, `.emacs`, `.nanorc` and
plugins are not used.

- **nano**: the shortcuts in the on-screen bar, plus mark and copy, search and
  replace, indent, insert file, and multiple buffers.
- **neovim**: normal, insert, visual and visual-line modes; counts, operators,
  motions, text objects, registers, marks, macros, `.` repeat, `/` search, and
  common `:` commands including `:s`, ranges, `:normal` and `:!cmd`.
  Not included: visual block, folds, windows, Lua/Vimscript.
- **emacs**: movement, region and kill ring, incremental search, query-replace,
  undo/redo, `C-u` counts, buffers, and a small set of `M-x` commands.
  Not included: Emacs Lisp, windows, keyboard macros.
- **terminal**: a real shell that can run full-screen programs, including the
  real `nvim` or `emacs`. `Shift-PgUp` / `Shift-PgDn` scroll back.

Files are coloured by language, recognised from the file name or a `#!` line,
using your terminal's own colour theme. Turn it off or on with `M-Y` in nano,
`:syntax off` / `:syntax on` in neovim, or `M-x font-lock-mode` in emacs. Files
over 2 million characters, or with a line over 5,000, stay plain.

## Mouse

- Click a mode name at the top to switch to it, or a shortcut in nano's bar to run it.
- Click in the text to move the cursor. Drag, double-click (word) or triple-click
  (line) to select; then cut or copy with the current mode's own keys.
- The wheel scrolls whichever pane it is over.
- Click the terminal to focus it. Programs there that use the mouse get it too.

To use your terminal's own selection instead, hold `Shift` while dragging
(`Option` or `Fn` in some macOS terminals), or turn the mouse off: `M-M` in nano,
`:set mouse=` in neovim (`:set mouse=a` to turn it on), or
`M-x xterm-mouse-mode` in emacs.

Press `^G` (nano), type `:help` (neovim) or `M-x help` (emacs) for a key summary.

If V_Edit is killed with unsaved changes, it writes them to
`<file>.v_edit-rescue`.

## Development

```bash
pip install -e '.[test]'
```

```bash
pytest
```

| File                              | Role                                        |
|-----------------------------------|---------------------------------------------|
| `v_edit/buffer.py`                | text, undo, search, file I/O                |
| `v_edit/base.py`                  | shared prompt and command machinery         |
| `v_edit/{nano,vim,emacs}.py`      | the three keymaps                           |
| `v_edit/terminal.py`              | shell on a pty, with [pyte] as the emulator |
| `v_edit/app.py`                   | buffers, clipboard, mode switching          |
| `v_edit/syntax.py`                | syntax colours, using [Pygments]            |
| `v_edit/mouse.py`                 | clicks, drags and the wheel                 |
| `v_edit/ui.py`, `v_edit/keys.py`  | drawing and input decoding                  |

[Pygments]: https://pygments.org
[pyte]: https://github.com/selectel/pyte
