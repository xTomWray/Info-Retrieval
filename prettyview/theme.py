"""Themes: every colour, stroke width, corner radius and font PrettyView draws with.

A theme is a small set of named tokens. Drawing code refers only to the tokens (through the
CSS and markers built here), so a theme, an override of a few tokens in the config
(``"theme_overrides"``), or a theme file of one's own (``"theme": "my-theme.json"``, which may
``"extends"`` a built-in theme) changes the look without touching the drawing code.

Built-in themes:

``mono``
    Black on white, no colour: the strict print fallback (and the IEEE default before colour).
``modern`` (the default)
    Light background; one hue per element family, as a soft tint with a stronger outline of the
    same hue and dark text. Hues are chosen to stay apart under protan, deutan and tritan colour
    vision (simulated, Machado et al. 2009) and every text/background pair meets WCAG AA.
``modern-dark``
    The same families on a dark background, for screens (the status page).

Families: ``structure`` (part, part def, port), ``behaviour`` (action, action def), ``item``
(item, item def, and item flows), ``external`` and ``store`` (given by config mappings, e.g. by
the definition a part is typed by), and ``neutral`` for everything else. Definitions and usages
of one family differ by shape (sharp vs rounded corners) and a slightly stronger tint, never by
colour alone; edge kinds differ by line style and arrowhead as well as colour.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from prettyview.common import FONT_STACK, PrettyViewError

Theme = dict[str, Any]

FAMILIES = ("structure", "behaviour", "item", "external", "store", "neutral")
FAMILY_OF = {  # element kind -> family; config mappings may set "external" or "store"
    "PartUsage": "structure",
    "PartDefinition": "structure",
    "PortUsage": "structure",
    "PortDefinition": "structure",
    "InterfaceUsage": "structure",
    "ConnectionUsage": "structure",
    "ConnectionDefinition": "structure",
    "ActionUsage": "behaviour",
    "ActionDefinition": "behaviour",
    "PerformActionUsage": "behaviour",
    "DecisionNode": "behaviour",
    "MergeNode": "behaviour",
    "ForkNode": "behaviour",
    "JoinNode": "behaviour",
    "StartNode": "behaviour",
    "DoneNode": "behaviour",
    "ItemUsage": "item",
    "ItemDefinition": "item",
}
EDGE_KINDS = (
    "connection",
    "flow",
    "succession",
    "binding",
    "composition",
    "typing",
    "specialization",
)

_MONO_FAMILY = {"stroke": "#000000", "fill": "#FFFFFF", "fill_def": "#FFFFFF"}

THEMES: dict[str, Theme] = {
    "mono": {
        "surface": "#FFFFFF",
        "frame": "#000000",
        "ink": "#000000",
        "muted": "#000000",
        "accent": "#000000",
        "mark": "#E6E6E6",
        "shadow": None,
        "families": {f: dict(_MONO_FAMILY) for f in FAMILIES},
        "edges": dict.fromkeys(EDGE_KINDS, "#000000"),
        "stroke": {"box": 0.75, "frame": 0.75, "edge": 0.6, "thin": 0.5},
        "radius": 4.0,
        "edge_radius": 0.0,
        "font": FONT_STACK,
        "family_legend": False,
    },
    "modern": {
        "surface": "#FFFFFF",
        "frame": "#3D4754",
        "ink": "#1B2430",
        "muted": "#4A5565",
        "accent": "#B3261E",
        "mark": "#F9EEED",
        "shadow": None,
        "families": {
            "structure": {"stroke": "#2F6DB0", "fill": "#EEF3F9", "fill_def": "#DEE8F2"},
            "behaviour": {"stroke": "#127A5E", "fill": "#ECF4F2", "fill_def": "#D9EAE5"},
            "item": {"stroke": "#A8620A", "fill": "#F8F2EB", "fill_def": "#F1E6D8"},
            "external": {"stroke": "#9A4C84", "fill": "#F7F1F5", "fill_def": "#EFE2EB"},
            "store": {"stroke": "#3F4A57", "fill": "#F0F1F2", "fill_def": "#E0E2E4"},
            "neutral": {"stroke": "#3D4754", "fill": "#FFFFFF", "fill_def": "#FFFFFF"},
        },
        "edges": {
            "connection": "#3D4754",
            "flow": "#A8620A",
            "succession": "#127A5E",
            "binding": "#5F6B7A",
            "composition": "#3D4754",
            "typing": "#3D4754",
            "specialization": "#3D4754",
        },
        "stroke": {"box": 0.8, "frame": 0.75, "edge": 0.7, "thin": 0.5},
        "radius": 4.0,
        "edge_radius": 3.0,
        "font": FONT_STACK,
        "family_legend": True,
    },
    "modern-dark": {
        "surface": "#12171D",
        "frame": "#7F8A96",
        "ink": "#E8EDF2",
        "muted": "#AEB8C3",
        "accent": "#F07167",
        "mark": "#312427",
        "shadow": None,
        "families": {
            "structure": {"stroke": "#78B0E8", "fill": "#202C39", "fill_def": "#28394A"},
            "behaviour": {"stroke": "#4FC4A0", "fill": "#1B2F2F", "fill_def": "#1F3D3A"},
            "item": {"stroke": "#E3A857", "fill": "#2F2B25", "fill_def": "#40372A"},
            "external": {"stroke": "#D892C4", "fill": "#2E2834", "fill_def": "#3E3242"},
            "store": {"stroke": "#C2CAD3", "fill": "#2B3036", "fill_def": "#393E45"},
            "neutral": {"stroke": "#9AA5B1", "fill": "#12171D", "fill_def": "#12171D"},
        },
        "edges": {
            "connection": "#9AA5B1",
            "flow": "#E3A857",
            "succession": "#4FC4A0",
            "binding": "#8F9AA6",
            "composition": "#9AA5B1",
            "typing": "#9AA5B1",
            "specialization": "#9AA5B1",
        },
        "stroke": {"box": 0.8, "frame": 0.75, "edge": 0.7, "thin": 0.5},
        "radius": 4.0,
        "edge_radius": 3.0,
        "font": FONT_STACK,
        "family_legend": True,
    },
}
DEFAULT = "modern"


def _merge(base: Any, extra: Any) -> Any:
    if isinstance(base, dict) and isinstance(extra, dict):
        out = dict(base)
        for key, value in extra.items():
            out[key] = _merge(base.get(key), value) if key in base else value
        return out
    return copy.deepcopy(extra)


def load_theme(config: dict[str, Any], name: str | None = None) -> Theme:
    """The theme the config (or the command line) names, with the config's overrides."""
    choice = name or str(config.get("theme", DEFAULT))
    if choice in THEMES:
        theme = copy.deepcopy(THEMES[choice])
        theme["name"] = choice
    else:
        path = Path(choice)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            known = ", ".join(sorted(THEMES))
            raise PrettyViewError(
                f"theme {choice!r}: not one of {known}, nor a JSON file"
            ) from error
        base = str(data.pop("extends", DEFAULT))
        if base not in THEMES:
            raise PrettyViewError(f"theme {choice!r} extends an unknown theme {base!r}")
        theme = _merge(THEMES[base], data)
        theme["name"] = path.stem
    theme = dict(_merge(theme, config.get("theme_overrides", {})))
    missing = [f for f in FAMILIES if f not in theme.get("families", {})]
    if missing:
        raise PrettyViewError(f"theme {theme['name']!r} lacks the families {missing}")
    return theme


# ---- colour arithmetic: WCAG contrast and colour-vision simulation -----------------------------


def _channels(colour: str) -> list[float]:
    text = colour.lstrip("#")
    return [int(text[i : i + 2], 16) / 255 for i in (0, 2, 4)]


def _linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(colour: str) -> float:
    r, g, b = (_linear(c) for c in _channels(colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """WCAG 2 contrast ratio of two colours."""
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


CVD = {  # Machado, Oliveira and Fernandes (2009), severity 1.0, on linear RGB
    "protan": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
    "deutan": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.011820, 0.042940, 0.968881),
    ),
    "tritan": (
        (1.255528, -0.076749, -0.178779),
        (-0.078411, 0.930809, 0.147602),
        (0.004733, 0.691367, 0.303900),
    ),
}


def lab(colour: str, vision: str | None = None) -> tuple[float, float, float]:
    """CIE L*a*b* (D65) of a colour, as seen with the given colour-vision deficiency."""
    rgb = [_linear(c) for c in _channels(colour)]
    if vision:
        m = CVD[vision]
        rgb = [max(0.0, min(1.0, sum(m[i][j] * rgb[j] for j in range(3)))) for i in range(3)]
    r, g, b = rgb
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t: float) -> float:
        return float(t ** (1 / 3)) if t > 0.008856 else 7.787 * t + 16 / 116

    return 116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))


def text_pairs(theme: Theme) -> list[tuple[str, str, str]]:
    """Every (what, text colour, background colour) a figure in this theme can show."""
    pairs = [
        ("ink on surface", theme["ink"], theme["surface"]),
        ("muted on surface", theme["muted"], theme["surface"]),
        ("ink on mark", theme["ink"], theme["mark"]),
        ("muted on mark", theme["muted"], theme["mark"]),
    ]
    for name, family in theme["families"].items():
        for fill in ("fill", "fill_def"):
            pairs.append((f"ink on {name} {fill}", theme["ink"], family[fill]))
            pairs.append((f"muted on {name} {fill}", theme["muted"], family[fill]))
    return pairs


def graphic_pairs(theme: Theme) -> list[tuple[str, str, str]]:
    """Lines and outlines against what they are drawn on (WCAG non-text contrast)."""
    pairs = [(f"{k} edge on surface", c, theme["surface"]) for k, c in theme["edges"].items()]
    pairs.append(("frame on surface", theme["frame"], theme["surface"]))
    pairs.append(("accent on surface", theme["accent"], theme["surface"]))
    for name, family in theme["families"].items():
        pairs.append((f"{name} outline on surface", family["stroke"], theme["surface"]))
    return pairs


# ---- what drawing code uses -------------------------------------------------------------------


def css(theme: Theme) -> str:
    """The style sheet of a figure: sizes of text, then every colour and width by token."""
    s = theme["stroke"]
    rules = [
        f"text{{fill:{theme['ink']}}}",
        f".kw{{font-size:7px;font-style:italic;fill:{theme['muted']}}}",
        ".nm{font-size:8px;font-weight:700}.rw{font-size:7px}.lb{font-size:7px}.pl{font-size:7px}",
        f".ct{{font-size:7px;font-style:italic;fill:{theme['muted']}}}",
        ".ttl{font-size:8px;font-weight:700}",
        f".bg{{fill:{theme['surface']}}}",
        f".fr{{fill:none;stroke:{theme['frame']};stroke-width:{s['frame']}}}",
        f".bx{{stroke-width:{s['box']}}}.bx.dash{{stroke-dasharray:3 2}}",
        f".bx.ctr{{fill:{theme['surface']}}}.bx.mark{{fill:{theme['mark']}}}",
        f".sep{{stroke-width:{s['thin']}}}",
        f".pin{{fill:{theme['surface']};stroke-width:{s['edge']}}}",
        f".ln{{fill:none;stroke-width:{s['edge']}}}.ln.dash{{stroke-dasharray:2.5 1.8}}",
        f".pill{{fill:{theme['surface']};stroke:{theme['accent']};stroke-width:{s['thin']}}}",
        f".lbg{{fill:{theme['surface']}}}",
        f".rowfill{{fill:{theme['mark']}}}",
        f".rowbox{{fill:none;stroke:{theme['muted']};stroke-width:{s['thin']};"
        "stroke-dasharray:2 1.5}",
    ]
    for name, f in theme["families"].items():
        rules.append(
            f".f-{name} .bx{{fill:{f['fill']};stroke:{f['stroke']}}}"
            f".f-{name} .bx.def{{fill:{f['fill_def']}}}"
            f".f-{name} .bx.ctr{{fill:{theme['surface']}}}"
            f".f-{name} .bx.mark{{fill:{theme['mark']}}}"
            f".f-{name} .sep,.f-{name} .pin{{stroke:{f['stroke']}}}"
            f".f-{name} .solid{{fill:{f['stroke']};stroke:none}}"
            f".f-{name} .ring{{fill:{theme['surface']};stroke:{f['stroke']};"
            f"stroke-width:{s['box']}}}"
        )
    for kind, colour in theme["edges"].items():
        rules.append(f".{kind} .ln{{stroke:{colour}}}.{kind} .jn{{fill:{colour}}}")
    if theme.get("shadow"):
        rules.append(f".sh{{fill:{theme['shadow']};fill-opacity:.12}}")
    return "".join(rules)


def markers(theme: Theme) -> str:
    """Arrowheads and diamonds, one set per edge kind in that kind's colour."""
    e, w, surface = theme["edges"], theme["stroke"]["edge"], theme["surface"]

    def marker(ident: str, box: str, ref: str, size: str, path: str) -> str:
        return (
            f'<marker id="{ident}" viewBox="{box}" {ref} {size} markerUnits="userSpaceOnUse" '
            f'orient="auto">{path}</marker>'
        )

    return (
        "<defs>"
        + marker(
            "m-flow",
            "0 0 8 6",
            'refX="8" refY="3"',
            'markerWidth="8" markerHeight="6"',
            f'<path d="M0,0 L8,3 L0,6 z" fill="{e["flow"]}"/>',
        )
        + marker(
            "m-succession",
            "0 0 8 6",
            'refX="8" refY="3"',
            'markerWidth="8" markerHeight="6"',
            f'<path d="M0,0 L8,3 L0,6" fill="none" stroke="{e["succession"]}" stroke-width="{w}"/>',
        )
        + marker(
            "m-typing",
            "0 0 10 8",
            'refX="10" refY="4"',
            'markerWidth="10" markerHeight="8"',
            f'<path d="M0,0 L10,4 L0,8 z" fill="{surface}" stroke="{e["typing"]}" '
            f'stroke-width="{w}"/>',
        )
        + marker(
            "m-specialization",
            "0 0 10 8",
            'refX="10" refY="4"',
            'markerWidth="10" markerHeight="8"',
            f'<path d="M0,0 L10,4 L0,8 z" fill="{surface}" stroke="{e["specialization"]}" '
            f'stroke-width="{w}"/>',
        )
        + marker(
            "m-typing-dot",
            "0 0 6 6",
            'refX="3" refY="3"',
            'markerWidth="6" markerHeight="6"',
            f'<circle cx="3" cy="3" r="1.8" fill="{e["typing"]}"/>',
        )
        + marker(
            "m-composition",
            "0 0 12 6",
            'refX="0" refY="3"',
            'markerWidth="12" markerHeight="6"',
            f'<path d="M0,3 L6,0 L12,3 L6,6 z" fill="{e["composition"]}"/>',
        )
        + "</defs>"
    )
