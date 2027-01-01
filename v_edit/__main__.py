"""Command line entry point."""
import argparse
import locale
import os
import sys

from . import __version__


def main(gui=False):
    ap = argparse.ArgumentParser(
        prog="v_edit", description="A text editor that switches between nano, neovim, emacs and terminal modes.",
        epilog="Switch modes at any time with F1-F4 or Alt-1 to Alt-4.")
    ap.add_argument("files", nargs="*", help="files to open")
    ap.add_argument("-m", "--mode", choices=("nano", "neovim", "emacs", "terminal"),
                    default=os.environ.get("V_EDIT_MODE", "nano"),
                    help="starting mode (default: $V_EDIT_MODE or nano)")
    ap.add_argument("-g", "--gui", action="store_true", default=gui, help="open in a window of its own")
    ap.add_argument("--version", action="version", version=f"V_Edit {__version__}")
    args = ap.parse_args()
    if args.mode not in ("nano", "neovim", "emacs", "terminal"):
        ap.error(f"invalid V_EDIT_MODE: {args.mode}")
    for path in args.files:
        if os.path.isdir(path):
            ap.error(f"{path} is a directory")
    if not args.gui and not (sys.stdin.isatty() and sys.stdout.isatty()):
        ap.error("must be run in a terminal")
    locale.setlocale(locale.LC_ALL, "")
    try:
        if args.gui:
            from .gui import main as run
        else:
            from .ui import main as run
    except ModuleNotFoundError as e:
        if e.name in ("tkinter", "_tkinter"):
            sys.exit("The V_Edit window needs Tk, a part of Python that some systems package separately.\n"
                     "Debian/Ubuntu: sudo apt install python3-tk   Fedora: sudo dnf install python3-tkinter\n"
                     "Homebrew: brew install python-tk")
        sys.exit(f"v_edit needs the '{e.name}' package: pip install {e.name}")
    run(args.files, args.mode)


def gui_main():
    main(gui=True)


if __name__ == "__main__":
    main()
