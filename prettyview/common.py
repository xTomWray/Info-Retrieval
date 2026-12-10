"""Shared types, the error class, text measure and the sizes every module uses."""

from __future__ import annotations

from typing import Any

__version__ = "0.1.0"

Element = dict[str, Any]
Point = tuple[float, float]
Rect = tuple[float, float, float, float]  # x0, y0, x1, y1


class PrettyViewError(Exception):
    """An input PrettyView will not draw, or a figure that fails its checks."""


# ---- text measure (Helvetica metrics; Arial and Liberation Sans share them) -------------------

_REGULAR = (
    "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 "
    "556 556 556 278 278 584 584 584 556 1015 667 667 722 722 667 611 778 722 278 500 667 556 833 "
    "722 778 667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556 333 556 556 500 556 "
    "556 278 556 556 222 222 500 222 833 556 556 556 556 333 500 278 556 500 722 500 500 500 334 "
    "260 334 584"
)
_BOLD = (
    "278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 "
    "556 556 556 333 333 584 584 584 611 975 722 722 722 722 667 611 778 722 278 556 722 611 833 "
    "722 778 667 778 722 667 611 722 667 944 667 667 611 333 278 333 584 556 333 556 611 556 611 "
    "556 333 611 611 278 278 556 278 889 611 611 611 611 389 556 333 611 556 778 556 556 500 389 "
    "280 389 584"
)
WIDTHS = {False: [int(x) for x in _REGULAR.split()], True: [int(x) for x in _BOLD.split()]}


def text_width(text: str, size: float, bold: bool = False) -> float:
    table = WIDTHS[bold]
    units = sum(table[ord(c) - 32] if 32 <= ord(c) <= 126 else 556 for c in text)
    return units / 1000 * size * 1.03  # 3 % margin for hinting and fallback fonts


# ---- style ------------------------------------------------------------------------------------

FONT_STACK = "Helvetica, Arial, 'Liberation Sans', 'Nimbus Sans', sans-serif"
PRESETS = {"single": 252.0, "double": 515.5, "screen": 960.0}  # widths in pt: IEEE 3.5 in and
# 7.16 in columns (the paper presets), and a screen width for the status page and slides
PAPER = ("single", "double")
PAGE_HEIGHT = 700.0  # pt: what a paper figure may take of an IEEE page
NAME, SMALL, MIN_TEXT = 8.0, 7.0, 7.0
PAD, GAP_X, GAP_Y, MARGIN = 5.0, 34.0, 16.0, 6.0
PIN = 5.0
PIN_STEP = 13.0

PIN_TEXT = 6.5 * 1.08  # pill text: 7 pt once IEEE-scaled figures stay at 100 %
ROW_H = SMALL * 1.45
