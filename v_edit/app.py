"""Editor state shared by every mode. Has no screen code, so tests can drive it."""
import os
import sys

from .buffer import Buffer
from .emacs import Emacs
from .keys import Paste
from .nano import Nano
from .vim import Vim

MODES = ("nano", "neovim", "emacs", "terminal")
SWITCH_KEYS = {**{f"<f{i + 1}>": m for i, m in enumerate(MODES)},
               **{f"M-{i + 1}": m for i, m in enumerate(MODES)}}

HELP = """\
V_Edit: one buffer, four modes. (Close this buffer to get back.)

  F1 / Alt-1   nano
  F2 / Alt-2   neovim
  F3 / Alt-3   emacs
  F4 / Alt-4   terminal: a real shell below your file. Press again to hide it.
  F5           zoom the terminal to full height, and back

Mouse: click a mode name, the text or the terminal; drag, double- or triple-click
to select; wheel to scroll. Hold Shift to use your terminal's own selection.

Copying and cutting also fill the system clipboard, and pasting uses it. In
neovim mode `:set clipboard=` keeps them apart ("+y and "+p still reach it).

Text, undo history, clipboard and last search carry over between modes.

NANO      ^O write  ^X exit  ^W search  ^\\ replace  ^K cut  ^U paste  M-A mark
          M-6 copy  M-U undo  M-E redo  ^_ go to line  ^R insert file
          M-, / M-. previous / next buffer   M-N line numbers   M-Y colours   M-M mouse

NEOVIM    motions, counts, operators, text objects, registers, marks, macros,
          visual and visual-line, dot repeat, / ? n N * #
          :w :q :wq :x :e :bn :bp :b :ls :bd :r :s :d :m :t :normal :noh
          :set number   :set mouse=   :syntax on/off   :!command   :nano :emacs :term

EMACS     C-x C-s save  C-x C-f open  C-x C-c quit  C-x b switch buffer
          C-SPC mark  C-w cut  M-w copy  C-y yank  M-y yank older
          C-s / C-r search  M-% replace  C-/ undo  M-_ redo  C-u count  M-x
          M-x font-lock-mode  colours on/off   M-x xterm-mouse-mode  mouse on/off

TERMINAL  Shift-PgUp / Shift-PgDn scroll. All other keys go to the shell.
"""


class App:
    def __init__(self, paths=(), mode="nano", terminal=None, clipboard=None):
        self.msg = ""
        self.prompt = None          # (label, text, cursor) while asking for input
        self.hl = None              # compiled regex to highlight
        self.numbers = False
        self.mouse = True           # react to the mouse
        self.syntax = True          # colour the text
        self.height = 24            # rows of text visible; kept current by the UI
        self.quit = False
        self.clips = []             # shared clipboard ring of (text, linewise)
        self.clipboard = clipboard  # the system's: an object with set(text) and get()
        self.sysclip = True         # copy to and paste from it by default
        self._unsent = None         # text copied but not yet given to the system
        self._synced = None         # clipboard content we already know about
        self._pulled = False        # already looked at it during this key
        self.last_search = ""
        self.last_sub = None
        self.history = {}
        self.new_terminal = terminal    # factory, supplied by the UI
        self.term = None
        self.term_shown = self.term_zoom = False
        self.buffers, self.index = [], 0
        for p in paths:
            self.open(p)
        if not self.buffers:
            self.open(None)
        self.index = 0
        self.keymaps = {}
        self.editor = "nano"        # editing mode to return to from the terminal
        self.mode = None
        self._pending = None
        self._set_mode(mode)

    # ---- buffers ----------------------------------------------------------------
    @property
    def buf(self):
        return self.buffers[self.index]

    def open(self, path):
        if path:
            path = os.path.expanduser(path)
            for i, b in enumerate(self.buffers):
                if b.path and os.path.realpath(b.path) == os.path.realpath(path):
                    return self.select(i)
        try:
            b = Buffer(path)
        except OSError as e:
            self.msg = f"{path}: {e.strerror}"
            return
        blank = [x for x in self.buffers if not x.path and not x.modified and x.lines == [""]]
        self.buffers = [x for x in self.buffers if x not in blank] + [b]
        self.index = len(self.buffers) - 1
        if path and not os.path.exists(path):
            self.msg = f"{b.name}: new file"

    def select(self, i):
        self.index = i % len(self.buffers)

    def cycle_buffer(self, d):
        self.select(self.index + d)
        self.msg = f"Switched to {self.buf.name}"

    def close_buffer(self, quit_last=True):
        del self.buffers[self.index]
        if not self.buffers:
            if quit_last:
                self.quit = True
            self.buffers = [Buffer()]
        self.index = max(0, self.index - 1)

    def show_help(self):
        b = Buffer()
        b.lines = HELP.rstrip("\n").split("\n")
        b.path = None
        b.title = "[Help]"
        self.buffers.append(b)
        self.index = len(self.buffers) - 1

    # ---- clipboard -----------------------------------------------------------------
    def copy(self, text, linewise=False, system=None):
        """Remember copied text. `system` overrides whether other programs get it."""
        if not text:
            return
        system = self.sysclip if system is None else system
        if not system:
            self.pull()     # so older system text won't look newer than this
        self.clips = self.clips[-59:] + [(text, linewise)]
        if system:
            self._unsent = text

    def amend(self, text, linewise=False):
        """Replace the newest clipboard entry, e.g. when a cut grows."""
        self.clips[-1] = (text, linewise)
        if self.sysclip:
            self._unsent = text

    def flush_clipboard(self):
        """Give copied text to the system. Once per batch of keys, as it is slow."""
        text, self._unsent = self._unsent, None
        if text is None or not self.clipboard:
            return
        text = text.encode("utf-8", "replace").decode()
        self._synced = text
        try:
            self.clipboard.set(text)
        except Exception as e:
            self.msg = f"Copied in V_Edit, but not to the system clipboard: {e}"

    def _read_system(self):
        text = self.clipboard.get() if self.clipboard else None
        return text.replace("\r\n", "\n") if text else None

    def pull(self):
        """Adopt text that another program has copied since we last looked."""
        if not self.sysclip or self._unsent is not None or self._pulled:
            return
        self._pulled = True
        text = self._read_system()
        if text and text not in (self._synced, (self._synced or "").replace("\r\n", "\n")):
            self._synced = text
            self.clips = self.clips[-59:] + [(text, text.endswith("\n"))]

    def system_clip(self):
        """(text, linewise) now on the system clipboard, whatever `sysclip` says."""
        self.flush_clipboard()
        text = self._read_system()
        if not text:
            return self.clips[-1] if self.clips else ("", False)
        return next((c for c in reversed(self.clips) if c[0] == text), (text, text.endswith("\n")))

    def toggle_sysclip(self):
        self.sysclip = not self.sysclip
        self.msg = "System clipboard " + ("on" if self.sysclip else "off")

    @property
    def clip(self):
        self.pull()
        return self.clips[-1] if self.clips else ("", False)

    # ---- view helpers ------------------------------------------------------------------
    def center(self):
        self.buf.top = max(0, self.buf.cur[0] - self.height // 2)

    def toggle_numbers(self):
        self.numbers = not self.numbers

    def toggle_syntax(self):
        self.syntax = not self.syntax
        self.msg = "Syntax highlighting " + ("on" if self.syntax else "off")

    def toggle_mouse(self):
        self.mouse = not self.mouse
        self.msg = "Mouse support " + ("on" if self.mouse else "off")

    # ---- modes ---------------------------------------------------------------------------
    @property
    def keymap(self):
        return self.keymaps[self.editor]

    def switch(self, mode):
        """Request a mode change; applied once the current key is finished."""
        self._pending = mode

    def _set_mode(self, mode):
        if mode == self.mode:
            if mode == "terminal":      # pressed again: hide the panel
                self.term_shown = False
                mode = self.editor
            else:
                return
        old, self.mode = self.mode, mode
        self.prompt = None
        if self.editor in self.keymaps:
            self.keymap.stop()
        if mode == "terminal":
            if not self._start_terminal():
                self.mode = mode = old if old in MODES[:3] else self.editor
        else:
            self.editor = mode
            if old == "terminal":
                self.check_disk()
        if self.editor not in self.keymaps:
            self.keymaps[self.editor] = {"nano": Nano, "neovim": Vim, "emacs": Emacs}[self.editor](self)
        else:
            self.keymap.start()
        if self.mode == "terminal":
            self.buf.commit()

    def _start_terminal(self):
        if self.term and self.term.alive:
            self.term_shown = True
            return True
        try:
            self.term = self.new_terminal()
            self.term_shown = True
            return True
        except Exception as e:
            self.msg = f"Cannot start a terminal: {e}"
            return False

    def run_in_terminal(self, command):
        if self._start_terminal():
            self.term.write(command.encode() + b"\r")
            self.switch("terminal")

    def terminal_closed(self):
        self.term_shown = self.term_zoom = False
        self.term = None
        if self.mode == "terminal":
            self._set_mode(self.editor)

    def check_disk(self):
        """Pick up changes made to open files by programs run in the terminal."""
        for b in self.buffers:
            if b.path and b.changed_on_disk():
                if b.modified:
                    self.msg = f"{b.name} changed on disk, but has unsaved edits here"
                    continue
                try:
                    b.reload()
                    self.msg = f"{b.name} changed on disk; reloaded"
                except OSError as e:
                    self.msg = f"{b.path}: {e.strerror}"

    # ---- input -------------------------------------------------------------------------------
    def handle(self, key, raw=b""):
        self.msg = ""
        self._pulled = False
        if key in SWITCH_KEYS and not isinstance(key, Paste):
            self.switch(SWITCH_KEYS[key])
        elif key == "<f5>":
            if self.term_shown:
                self.term_zoom = not self.term_zoom
        elif self.mode == "terminal":
            if key in ("S-<pgup>", "S-<pgdn>"):
                half = max(1, self.term.screen.lines // 2)
                self.term.scroll(half if key == "S-<pgup>" else -half)
            else:
                self.term.send_key(key, raw)
        else:
            self.keymap.feed(key)
        if self._pending:
            mode, self._pending = self._pending, None
            self._set_mode(mode)
        self.buf.cur = self.buf.clamp(self.buf.cur)

    # ---- menu actions (GUI) ---------------------------------------------------------------------
    def to_editor(self):
        """Leave the terminal, or any half-finished command, for the editing mode."""
        if self.mode == "terminal":
            self._set_mode(self.editor)
        else:
            self.keymap.start()

    def undo(self, redo=False):
        self.to_editor()
        if not (self.buf.redo() if redo else self.buf.undo()):
            self.msg = "Nothing to " + ("redo" if redo else "undo")

    def copy_selection(self, cut=False):
        if self.mode == "terminal":
            text = self.term.selected_text()
            if text:
                self.copy(text, system=True)
                self.msg = f"Copied {len(text)} characters"
        elif self.keymap.selection() and not self.prompt:
            self.handle(self.keymap.CUT if cut else self.keymap.COPY)
            if self.clips:
                self.copy(*self.clips.pop(), system=True)

    def paste_system(self):
        text = self.system_clip()[0]
        if text:
            self.handle(Paste(text))

    def rescue(self):
        """Dump unsaved buffers next to their files after a crash or hangup."""
        saved = []
        for b in self.buffers:
            if b.modified:
                path = os.path.abspath((b.path or "unnamed") + ".v_edit-rescue")
                try:
                    with open(path, "wb") as f:
                        f.write(b.encoded())
                    saved.append(path)
                    print(f"Unsaved changes kept in {path}", file=sys.stderr)
                except OSError:
                    pass
        return saved
