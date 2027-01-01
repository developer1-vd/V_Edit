"""Terminal colour names and the xterm palette."""
from pyte.graphics import FG_BG_256 as XTERM

NAMES = {"black": 0, "red": 1, "green": 2, "brown": 3, "blue": 4, "magenta": 5, "cyan": 6, "white": 7}
NAMES.update({"bright" + n: i + 8 for n, i in list(NAMES.items())})
NAMES.update(brightyellow=11, yellow=3, bfightmagenta=13)   # (sic) pyte's own typo
HEX = {h: i for i, h in reversed(list(enumerate(XTERM)))}


def color_index(name):
    """Map a colour to an xterm palette index (-1 for the default)."""
    if isinstance(name, int):
        return name
    if name == "default":
        return -1
    if name in NAMES:
        return NAMES[name]
    if name not in HEX:
        try:
            rgb = [int(name[i:i + 2], 16) for i in (0, 2, 4)]
        except ValueError:
            return -1
        HEX[name] = min(range(16, 256), key=lambda i: sum(
            (a - int(XTERM[i][j * 2:j * 2 + 2], 16)) ** 2 for j, a in enumerate(rgb)))
    return HEX[name]
