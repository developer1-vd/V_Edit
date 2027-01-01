"""System clipboard access for the terminal version (the GUI uses Tk's)."""
import base64
import os
import shutil
import subprocess
import sys


def _tools():
    """(copy command, paste command) pairs to try, best first."""
    env = os.environ
    if sys.platform == "darwin":
        yield ["pbcopy"], ["pbpaste"]
    if env.get("WAYLAND_DISPLAY"):
        yield ["wl-copy"], ["wl-paste", "--no-newline"]
    if env.get("DISPLAY"):
        yield ["xclip", "-selection", "clipboard"], ["xclip", "-selection", "clipboard", "-o"]
        yield ["xsel", "--clipboard", "--input"], ["xsel", "--clipboard", "--output"]
    if env.get("TMUX"):     # -w also hands the text to the terminal around tmux
        yield ["tmux", "load-buffer", "-w", "-"], ["tmux", "save-buffer", "-"]


class CommandClipboard:
    """Uses a helper program such as xclip or pbcopy."""

    def __init__(self, copy, paste):
        self.copy, self.paste = copy, paste

    def set(self, text):
        # The helper may stay in the background to serve the clipboard, so it
        # must not inherit our terminal or a pipe we would wait on.
        subprocess.run(self.copy, input=text.encode(), stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=3, check=True, start_new_session=True)

    def get(self):
        try:
            out = subprocess.run(self.paste, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=2)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else None


class Osc52Clipboard:
    """Asks the terminal itself to set the clipboard; works over ssh.

    Terminals rarely allow reading it back, so pasting from other programs is
    left to the terminal's own paste key."""
    LIMIT = 74994       # many terminals ignore longer requests

    def __init__(self, write):
        self.write = write

    def set(self, text):
        data = base64.b64encode(text.encode())
        if len(data) > self.LIMIT:
            raise OSError("too long for this terminal")
        self.write(b"\x1b]52;c;" + data + b"\x07")

    def get(self):
        return None


def find(write=None):
    """The best clipboard here; `write` sends bytes to the terminal (for OSC 52)."""
    for copy, paste in _tools():
        if shutil.which(copy[0]) and shutil.which(paste[0]):
            return CommandClipboard(copy, paste)
    return Osc52Clipboard(write) if write else None
