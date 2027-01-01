"""Tk front end: V_Edit in its own window, with menus and dialogs."""
import os
import signal
import sys
import tkinter as tk
import traceback
from tkinter import filedialog, font, messagebox

from . import clipboard
from .app import MODES
from .colors import NAMES, XTERM
from .keys import Mouse, encode, plain
from .view import BAR, BOLD, DIM, ITALIC, PLAIN, REVERSE, SELECTED, UNDERLINE, View, width

MAC = sys.platform == "darwin"
FONTS = ("JetBrains Mono", "Cascadia Mono", "SF Mono", "Menlo", "Consolas", "DejaVu Sans Mono",
         "Ubuntu Mono", "Noto Sans Mono", "Liberation Mono", "Courier New")

THEMES = {
    "dark": dict(fg="#d8dee9", bg="#1e222a", bar="#2e3440", select="#47566f", dim="#7b8494", cursor="#e5c07b",
                 palette=("#3b4252 #e06c75 #98c379 #e5c07b #61afef #c678dd #56b6c2 #d8dee9 "
                          "#5c6370 #ff7b86 #b5e08f #ffd68a #7fc1ff #dc8ff2 #6fd3df #ffffff").split()),
    "light": dict(fg="#2b2f36", bg="#fbfbfa", bar="#e4e6ea", select="#bcd6f7", dim="#8a9099", cursor="#c2410c",
                  palette=("#2b2f36 #c5303a #3d7a2c #946200 #2160c4 #9333b0 #0f7480 #d5d8dd "
                           "#70757d #dc3f49 #4b9137 #a87200 #2f74e0 #a945c7 #16899a #ffffff").split()),
}

# Tk key names -> ours
KEYSYMS = {"Return": "<enter>", "KP_Enter": "<enter>", "BackSpace": "<bs>", "Tab": "<tab>", "ISO_Left_Tab": "<tab>",
           "Escape": "<esc>", "Delete": "<del>", "Insert": "<ins>", "Home": "<home>", "End": "<end>",
           "Prior": "<pgup>", "Next": "<pgdn>", "Left": "<left>", "Right": "<right>", "Up": "<up>", "Down": "<down>"}
KEYSYMS.update({"KP_" + k: v for k, v in list(KEYSYMS.items())})
KEYSYMS.update({f"F{i}": f"<f{i}>" for i in range(1, 13)})
PUNCTUATION = {"slash": "_", "underscore": "_", "minus": "_", "space": "@", "at": "@", "2": "@", "backslash": "\\",
               "bracketleft": "[", "bracketright": "]", "asciicircum": "^", "6": "^"}


def key_name(keysym, char, state):
    """Our name for a Tk key event, or None for keys we don't use."""
    shift, ctrl = state & 1, state & 4
    alt = state & 8 and not MAC         # there, 8 is Command and Option types symbols
    mods = ("C-" if ctrl else "") + ("M-" if alt else "")
    if keysym in KEYSYMS:
        return mods + ("S-" if shift else "") + KEYSYMS[keysym]
    if ctrl:
        letter = PUNCTUATION.get(keysym) or (keysym if len(keysym) == 1 and keysym.isascii() and keysym.isalpha() else "")
        if not letter:
            return None
        name = plain(chr(ord(letter.upper()) & 31))
        return "C-" + "M-" * bool(alt) + name[2:] if name.startswith("C-") else "M-" * bool(alt) + name
    if alt:
        return "M-" + char if len(char) == 1 and char.isprintable() else None
    return char if char and char.isprintable() else None


class TkClipboard:
    def __init__(self, root):
        self.root = root

    def set(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def get(self):
        for kind in ("UTF8_STRING", "STRING"):
            try:
                return self.root.clipboard_get(type=kind)
            except tk.TclError:
                pass
        return None


class GUI(View):
    colors = 1 << 24

    def __init__(self, root, paths, mode, theme):
        self.root = root
        families = set(font.families(root))
        family = next((f for f in FONTS if f in families), font.nametofont("TkFixedFont").actual("family"))
        self.font_size = 12
        # One font per combination of bold, italic and underline.
        self.fonts = {(b, i, u): font.Font(root, family=family, size=self.font_size, weight="bold" if b else "normal",
                                           slant="italic" if i else "roman", underline=bool(u))
                      for b in (0, 1) for i in (0, 1) for u in (0, 1)}
        self.theme = tk.StringVar(root, theme if theme in THEMES else "dark")
        self.canvas = tk.Canvas(root, highlightthickness=0, takefocus=True, cursor="xterm")
        self.scrollbar = tk.Scrollbar(root, command=self.on_scrollbar)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.grid = self.drawn = []
        self.measure()
        # Leave room for the menu, title bar and desktop panels.
        self.size = (max(12, min(34, (root.winfo_screenheight() - 140) // self.ch)),
                     max(40, min(100, int((root.winfo_screenwidth() - 60) // self.cw))))
        self.canvas.config(width=round(self.size[1] * self.cw), height=self.size[0] * self.ch)
        self.focused = True
        self.scheduled = None
        self.polling = False
        self.closing = False
        super().__init__(paths, mode, TkClipboard(root))
        self.build_menu()
        self.bind()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.report_callback_exception = self.on_error
        root.minsize(round(40 * self.cw), 12 * self.ch)
        self.canvas.focus_set()
        self.tick()
        self.refresh()

    # ---- drawing ---------------------------------------------------------------------
    def measure(self):
        """Learn the size of a character cell."""
        f = self.fonts[0, 0, 0]
        self.cw = f.measure("0" * 100) / 100
        self.ch = f.metrics("linespace") + 2
        self.fits = {}
        self.drawn = []

    def set_font_size(self, size):
        self.font_size = max(6, min(size, 48))
        for f in self.fonts.values():
            f.config(size=self.font_size)
        self.measure()
        self.fit()

    def fit(self, _=None):
        """Recompute rows and columns from the window size."""
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if w > 1 and h > 1:
            self.size = (max(5, int(h // self.ch)), max(20, int(w // self.cw)))
            self.drawn = []
        self.refresh()

    def refresh(self, delay=None):
        """Redraw soon; several calls make one redraw."""
        if self.scheduled is None and not self.closing:
            self.scheduled = self.root.after(delay, self.redraw) if delay else self.root.after_idle(self.redraw)

    def redraw(self):
        self.scheduled = None
        app = self.app
        if app.quit:
            self.finish()
            return
        app.flush_clipboard()
        self.draw()
        b = app.buf
        self.root.title(f"{'* ' if b.modified else ''}{getattr(b, 'title', None) or b.name} - V_Edit")
        n = len(b.lines)
        self.scrollbar.set(b.top / n, min(1, (b.top + app.height) / n))
        for var, value in ((self.mode_var, app.mode), (self.numbers_var, app.numbers), (self.syntax_var, app.syntax),
                           (self.sysclip_var, app.sysclip)):
            if var.get() != value:
                var.set(value)
        if app.term and not self.polling:
            self.polling = True
            self.root.after(10, self.poll)
        hl = self.highlighter()
        if hl and hl.pending and not app.term_zoom:
            self.refresh(5)

    def clear(self):
        h, w = self.size
        self.grid = [[(" ", PLAIN)] * w for _ in range(h)]

    def write(self, y, x, s, style):
        row = self.grid[y]
        for c in s:
            n = 1 if c.isascii() else width(c)
            if n == 0:          # combining mark: joins the character before it
                if x and row[x - 1][0]:
                    row[x - 1] = (row[x - 1][0] + c, row[x - 1][1])
                continue
            if x >= len(row):
                break
            row[x] = (c, style)
            if n == 2 and x + 1 < len(row):
                row[x + 1] = ("", style)
            x += n

    def color(self, c, default):
        if c in (-1, "default"):
            return default
        if isinstance(c, str):
            if c not in NAMES:
                return "#" + c
            c = NAMES[c]
        return self.palette["palette"][c] if c < 16 else "#" + XTERM[c]

    def resolve(self, style):
        """(text colour, background or None, font) for a style."""
        fg, bg, flags = style
        t = self.palette
        fg, bg = self.color(fg, t["fg"]), self.color(bg, None)
        if flags & REVERSE:
            fg, bg = bg or t["bg"], fg
        if flags & DIM:
            fg = t["dim"]
        if flags & BAR:
            bg = t["bar"]
        if flags & SELECTED:
            bg = t["select"]
        return fg, bg, self.fonts[bool(flags & BOLD), bool(flags & ITALIC), bool(flags & UNDERLINE)]

    def one_cell(self, s):
        """True if the font draws s exactly one cell wide, so it can join a run."""
        if s.isascii():
            return True
        if s not in self.fits:
            self.fits[s] = abs(self.fonts[0, 0, 0].measure(s) - self.cw) < 0.5
        return self.fits[s]

    def show(self, cursor):
        self.palette = THEMES[self.theme.get()]
        if len(self.drawn) != len(self.grid):
            self.canvas.delete("all")
            self.drawn = [None] * len(self.grid)
            self.canvas.config(bg=self.palette["bg"])
        for y, row in enumerate(self.grid):
            if row != self.drawn[y]:
                self.canvas.delete(f"r{y}")
                self.draw_row(y, row)
                self.drawn[y] = row
        self.draw_cursor(cursor)

    def draw_row(self, y, row):
        canvas, tag, top = self.canvas, f"r{y}", y * self.ch
        x = 0
        while x < len(row):
            style, start, text, joins = row[x][1], x, "", True
            while x < len(row) and row[x][1] == style and (joins or not row[x][0]):
                s = row[x][0]
                if not self.one_cell(s) and s:
                    if text:
                        break
                    joins = False       # odd width: place it on its own
                text += s
                x += 1
            fg, bg, fnt = self.resolve(style)
            if bg:
                # Bars reach the window's edge past the last whole column.
                right = round(x * self.cw)
                if x == len(row) and style[2] & BAR:
                    right = max(right, self.canvas.winfo_width())
                canvas.create_rectangle(round(start * self.cw), top, right, top + self.ch, fill=bg, width=0, tags=tag)
            if text.strip() or style[2] & UNDERLINE:
                canvas.create_text(round(start * self.cw), top + 1, text=text, anchor="nw", fill=fg, font=fnt, tags=tag)

    def draw_cursor(self, cursor):
        self.canvas.delete("cursor")
        if not cursor:
            return
        y = max(0, min(cursor[0], self.size[0] - 1))
        x = max(0, min(cursor[1], self.size[1] - 1))
        color = self.palette["cursor"]
        app = self.app
        text, style = self.grid[y][x]
        left, top = round(x * self.cw), y * self.ch
        right = round((x + max(1, width(text))) * self.cw)
        block = app.mode == "terminal" or (app.mode == "neovim" and app.keymap.state != "INSERT" and not app.prompt)
        if not self.focused:
            self.canvas.create_rectangle(left, top, right - 1, top + self.ch - 1, outline=color, tags="cursor")
        elif block:
            self.canvas.create_rectangle(left, top, right, top + self.ch, fill=color, width=0, tags="cursor")
            if text.strip():
                self.canvas.create_text(left, top + 1, text=text, anchor="nw", fill=self.palette["bg"],
                                        font=self.resolve(style)[2], tags="cursor")
        else:
            self.canvas.create_rectangle(left, top, left + 2, top + self.ch, fill=color, width=0, tags="cursor")

    # ---- input ---------------------------------------------------------------------------
    def bind(self):
        c = self.canvas
        c.bind("<Configure>", self.fit)
        c.bind("<KeyPress>", self.on_key)
        c.bind("<FocusIn>", lambda e: self.on_focus(True))
        c.bind("<FocusOut>", lambda e: self.on_focus(False))
        c.bind("<ButtonPress-1>", lambda e: self.on_mouse(e, 0))
        c.bind("<B1-Motion>", lambda e: self.on_mouse(e, 32))
        c.bind("<ButtonRelease-1>", lambda e: self.on_mouse(e, 0, release=True))
        c.bind("<ButtonPress-2>" if MAC else "<ButtonPress-3>", self.on_context_menu)
        c.bind("<MouseWheel>", lambda e: self.on_wheel(e, e.delta))
        if c.tk.call("tk", "windowingsystem") == "x11":
            c.bind("<Button-4>", lambda e: self.on_wheel(e, 1))
            c.bind("<Button-5>", lambda e: self.on_wheel(e, -1))

    def on_focus(self, focused):
        self.focused = focused
        if focused and self.app.mode != "terminal" and not self.app.prompt:
            self.app.check_disk()
        self.refresh()

    def shortcut(self, e):
        """Window-level shortcuts; returns the action or None."""
        sym = e.keysym.lower()
        if MAC and e.state & 8:
            shift = e.state & 1
            return {"c": self.copy, "x": self.cut, "v": self.paste, "s": self.save_as if shift else self.save,
                    "o": self.open, "n": self.new, "w": self.close, "q": self.quit, "a": self.select_all,
                    "z": self.redo if shift else self.undo, "plus": self.bigger, "equal": self.bigger,
                    "minus": self.smaller, "0": self.normal_size}.get(sym, lambda: None)
        if e.state & 4:
            if e.state & 1 and sym in "cxv":
                return {"c": self.copy, "x": self.cut, "v": self.paste}[sym]
            return {"plus": self.bigger, "equal": self.bigger, "kp_add": self.bigger, "minus": self.smaller,
                    "kp_subtract": self.smaller, "0": self.normal_size}.get(sym)
        if e.state & 1 and sym == "insert":
            return self.paste
        return None

    def on_key(self, e):
        action = self.shortcut(e)
        if action:
            action()
        else:
            key = key_name(e.keysym, e.char, e.state)
            if key:
                # An input method may deliver several characters at once.
                for k in [key] if e.keysym in KEYSYMS or e.state & 12 else key:
                    self.app.handle(k, encode(k))
        self.refresh()
        return "break"      # keep Tk from moving the focus or opening menus

    def on_mouse(self, e, code, release=False):
        self.canvas.focus_set()
        self.mouse.handle(Mouse(code, int(e.x // self.cw), int(e.y // self.ch), release))
        self.refresh()

    def on_wheel(self, e, delta):
        if e.state & 4:
            self.set_font_size(self.font_size + (1 if delta > 0 else -1))
        elif delta:
            self.mouse.handle(Mouse(64 if delta > 0 else 65, int(e.x // self.cw), int(e.y // self.ch), False))
        self.refresh()
        return "break"

    def on_scrollbar(self, what, value, unit=None):
        app = self.app
        if app.prompt:
            return
        b = app.buf
        if what == "moveto":
            n = round(float(value) * len(b.lines)) - b.top
        else:
            n = int(value) * (app.height - 1 if unit == "pages" else 3)
        app.keymap.scroll(n)
        self.refresh()

    def on_context_menu(self, e):
        self.edit_menu.tk_popup(e.x_root, e.y_root)

    def poll(self):
        """Read shell output while a terminal is open."""
        self.polling = False
        app = self.app
        if self.closing or not app.term:
            return
        busy = False
        for _ in range(8):      # bounded, so endless output can't freeze the window
            if not app.term or not self.read_terminal():
                break
            busy = True
        if app.term:
            app.term.write()    # whatever the shell wasn't ready for earlier
            self.polling = True
            self.root.after(5 if busy else 20, self.poll)
        if busy or not app.term:
            self.refresh()

    def tick(self):
        """Regularly run Python code, so that signals get handled."""
        if not self.closing:
            self.ticker = self.root.after(250, self.tick)

    def on_error(self, kind, value, tb):
        if issubclass(kind, SystemExit):
            raise value
        traceback.print_exception(kind, value, tb)
        self.app.msg = f"Internal error: {value}"
        self.refresh()

    # ---- menus -------------------------------------------------------------------------------
    def build_menu(self):
        root, app = self.root, self.app
        self.mode_var = tk.StringVar(root, app.mode)
        self.numbers_var = tk.BooleanVar(root, app.numbers)
        self.syntax_var = tk.BooleanVar(root, app.syntax)
        self.sysclip_var = tk.BooleanVar(root, app.sysclip)
        bar = tk.Menu(root, tearoff=False)

        def menu(label, *items):
            m = tk.Menu(bar, tearoff=False)
            for item in items:
                if item is None:
                    m.add_separator()
                else:
                    name, fn, mac, other = (*item, "", "")[:4]
                    m.add_command(label=name, command=self.then_refresh(fn), accelerator=mac if MAC else other)
            bar.add_cascade(label=label, menu=m)
            return m

        def toggle(m, label, var, attr):
            m.add_checkbutton(label=label, variable=var,
                              command=self.then_refresh(lambda: setattr(app, attr, var.get())))

        # Elsewhere only keys no mode uses are taken, so most items have none.
        menu("File", ("New", self.new, "Cmd-N"), ("Open...", self.open, "Cmd-O"), None,
             ("Save", self.save, "Cmd-S"), ("Save As...", self.save_as, "Cmd-Shift-S"), None,
             ("Close File", self.close, "Cmd-W"), ("Quit", self.quit, "Cmd-Q"))
        self.edit_menu = menu("Edit", ("Undo", self.undo, "Cmd-Z"), ("Redo", self.redo, "Cmd-Shift-Z"), None,
                              ("Cut", self.cut, "Cmd-X", "Ctrl+Shift+X"), ("Copy", self.copy, "Cmd-C", "Ctrl+Shift+C"),
                              ("Paste", self.paste, "Cmd-V", "Ctrl+Shift+V"), None,
                              ("Select All", self.select_all, "Cmd-A"))
        m = tk.Menu(bar, tearoff=False)
        for i, name in enumerate(MODES):
            m.add_radiobutton(label=name.capitalize(), value=name, variable=self.mode_var, accelerator=f"F{i + 1}",
                              command=self.then_refresh(lambda n=name: self.set_mode(n)))
        bar.add_cascade(label="Mode", menu=m)
        m = menu("View", ("Larger Text", self.bigger, "Cmd-+", "Ctrl++"), ("Smaller Text", self.smaller, "Cmd--", "Ctrl+-"),
                 ("Normal Size", self.normal_size, "Cmd-0", "Ctrl+0"), None,
                 ("Zoom Terminal", lambda: app.handle("<f5>"), "F5", "F5"), None)
        toggle(m, "Line Numbers", self.numbers_var, "numbers")
        toggle(m, "Syntax Colours", self.syntax_var, "syntax")
        toggle(m, "Share System Clipboard", self.sysclip_var, "sysclip")
        m.add_separator()
        for name in THEMES:
            m.add_radiobutton(label=f"{name.capitalize()} Theme", value=name, variable=self.theme,
                              command=self.then_refresh(self.repaint))
        menu("Help", ("Key Summary", self.help))
        root.config(menu=bar)
        if MAC:
            root.createcommand("::tk::mac::Quit", self.quit)

    def then_refresh(self, fn):
        def run():
            fn()
            self.refresh()
        return run

    def repaint(self):
        self.drawn = []

    def set_mode(self, mode):
        if mode != self.app.mode:
            self.app.handle(f"<f{MODES.index(mode) + 1}>")

    def undo(self):
        self.app.undo()

    def redo(self):
        self.app.undo(redo=True)

    def copy(self):
        self.app.copy_selection()

    def cut(self):
        self.app.copy_selection(cut=True)

    def paste(self):
        self.app.paste_system()

    def select_all(self):
        self.app.to_editor()
        self.app.keymap.mouse_select((0, 0), self.app.buf.end(), False)

    def bigger(self):
        self.set_font_size(self.font_size + 1)

    def smaller(self):
        self.set_font_size(self.font_size - 1)

    def normal_size(self):
        self.set_font_size(12)

    def help(self):
        self.app.to_editor()
        self.app.show_help()

    # ---- files ---------------------------------------------------------------------------------
    def folder(self):
        path = self.app.buf.path
        return os.path.dirname(os.path.abspath(path)) if path else os.getcwd()

    def new(self):
        self.app.to_editor()
        self.app.open(None)

    def open(self):
        for path in filedialog.askopenfilenames(parent=self.root, initialdir=self.folder()) or ():
            self.app.to_editor()
            self.app.open(path)

    def save(self):
        """Save the current file; returns True if it is now safely on disk."""
        b = self.app.buf
        if not b.path:
            return self.save_as()
        if b.changed_on_disk() and not messagebox.askyesno(
                "V_Edit", f"{b.name} changed on disk since it was read. Overwrite it?", parent=self.root):
            return False
        return self.write_file(b.path)

    def save_as(self):
        b = self.app.buf
        path = filedialog.asksaveasfilename(parent=self.root, initialdir=self.folder(),     # asks before overwriting
                                            initialfile=b.name if b.path else "")
        return bool(path) and self.write_file(path)

    def write_file(self, path):
        self.app.to_editor()
        try:
            self.app.buf.save(path)
        except OSError as e:
            messagebox.showerror("V_Edit", f"Could not save {path}: {e.strerror}", parent=self.root)
            return False
        self.app.msg = f"Saved {path}"
        return True

    def may_discard(self):
        """Offer to save the current file; returns False to cancel."""
        b = self.app.buf
        if not b.modified:
            return True
        answer = messagebox.askyesnocancel("V_Edit", f"Save changes to {b.name}?", parent=self.root)
        return self.save() if answer else answer is False

    def close(self):
        self.app.to_editor()
        if self.may_discard():
            self.app.close_buffer(quit_last=False)

    def quit(self):
        for i, b in enumerate(self.app.buffers):
            if b.modified:
                self.app.to_editor()
                self.app.select(i)
                self.refresh()
                if not self.may_discard():
                    return
        self.app.quit = True
        self.refresh()

    def finish(self):
        if self.closing:
            return
        self.closing = True
        self.app.flush_clipboard()
        self.hand_over_clipboard()
        if self.app.term:
            self.app.term.close()
        self.root.after_cancel(self.ticker)
        self.root.destroy()

    def hand_over_clipboard(self):
        """On X11 copied text vanishes with its window, so leave it with xclip."""
        try:
            if self.root.tk.call("tk", "windowingsystem") == "x11" and self.app._synced \
                    and self.app.clipboard.get() == self.app._synced:
                helper = clipboard.find()
                if helper:
                    helper.set(self.app._synced)
        except Exception:
            pass


def main(paths, mode):
    def die(*_):
        raise SystemExit(1)

    for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(s, die)
    try:
        root = tk.Tk(className="V_Edit")
    except tk.TclError as e:
        raise SystemExit(f"v_edit: cannot open a window: {e}")
    gui = GUI(root, paths, mode, os.environ.get("V_EDIT_THEME", "dark"))
    try:
        root.mainloop()
    finally:
        if not gui.closing:
            gui.app.rescue()
            if gui.app.term:
                gui.app.term.close()
