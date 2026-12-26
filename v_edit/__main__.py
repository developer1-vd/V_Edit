"""Command line entry point."""
import argparse
import locale
import os
import sys

from . import __version__


def main():
    ap = argparse.ArgumentParser(
        prog="v_edit", description="A text editor that switches between nano, neovim, emacs and terminal modes.",
        epilog="Switch modes at any time with F1-F4 or Alt-1 to Alt-4.")
    ap.add_argument("files", nargs="*", help="files to open")
    ap.add_argument("-m", "--mode", choices=("nano", "neovim", "emacs", "terminal"),
                    default=os.environ.get("V_EDIT_MODE", "nano"),
                    help="starting mode (default: $V_EDIT_MODE or nano)")
    ap.add_argument("--version", action="version", version=f"V_Edit {__version__}")
    args = ap.parse_args()
    if args.mode not in ("nano", "neovim", "emacs", "terminal"):
        ap.error(f"invalid V_EDIT_MODE: {args.mode}")
    for path in args.files:
        if os.path.isdir(path):
            ap.error(f"{path} is a directory")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        ap.error("must be run in a terminal")
    locale.setlocale(locale.LC_ALL, "")
    try:
        from .ui import main as run
    except ModuleNotFoundError as e:
        sys.exit(f"v_edit needs the '{e.name}' package: pip install {e.name}")
    run(args.files, args.mode)


if __name__ == "__main__":
    main()
