"""The SVG: notation, legend and provenance metadata; every colour comes from the theme."""

from __future__ import annotations

import json
from typing import Any

from prettyview.common import (
    MARGIN,
    NAME,
    PAD,
    PIN,
    PIN_TEXT,
    ROW_H,
    SMALL,
    __version__,
    text_width,
)
from prettyview.diagram import Diagram, Edge, Node, Row
from prettyview.model import Model
from prettyview.routing import _pin_label_rect
from prettyview.style import _Placeholder
from prettyview.theme import FAMILY_OF, Theme, css, load_theme, markers


def _f(v: float) -> str:
    text = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _el(tag: str, attrs: dict[str, Any], text: str | None = None) -> str:
    """One SVG element; numbers are written with at most two decimals."""
    parts = [tag]
    for key, value in attrs.items():
        shown = (
            _f(value) if isinstance(value, float | int) and not isinstance(value, bool) else value
        )
        parts.append(f'{key}="{_esc(str(shown))}"')
    head = "<" + " ".join(parts)
    return head + "/>" if text is None else f"{head}>{_esc(text)}</{tag}>"


MARKED = {
    "flow": "marker-end",
    "succession": "marker-end",
    "typing": "marker-end",
    "specialization": "marker-end",
    "composition": "marker-start",
}
NOTATION = {  # edge kind -> legend text
    "connection": "connection",
    "composition": "composite part (role name)",
    "typing": "defined by",
    "specialization": "specializes",
    "flow": "item flow, labelled with the item type",
    "succession": "succession (then)",
    "binding": "binding connector (=)",
}
FAMILY_NAMES = {
    "structure": "structure",
    "behaviour": "behaviour",
    "item": "items",
    "external": "external",
    "store": "store",
}


def family(node: Node) -> str:
    return node.style.family or FAMILY_OF.get(node.element["@type"], "neutral")


def svg(diagram: Diagram, model: Model, config: dict[str, Any], theme: Theme | None = None) -> str:
    theme = theme or load_theme(config)
    ox, oy = MARGIN, MARGIN + 16
    legend = _legend_entries(diagram, model, config, theme)
    spans = [indent + text_width(t, SMALL) for _, t, indent in legend]
    column = max(spans or [0]) + 16
    columns = 2 if len(legend) > 4 and 2 * column <= diagram.width else 1  # beside each other
    rows = -(-len(legend) // columns)
    legend_h = 12.0 * rows + (6 if legend else 0)
    legend_w = column * columns - 16 if legend else 0.0
    inner = max(diagram.width, legend_w, text_width(diagram.title, 8, True) + 24)
    width = inner + 2 * MARGIN
    height = diagram.height + 16 + 2 * MARGIN + legend_h
    diagram.figure = (width, height)  # the whole figure, legend included, for --check
    view = str(diagram.view.get("qualifiedName") or model.name(diagram.view))
    meta = {
        "generator": f"PrettyView {__version__}",
        "validator": model.stamp["validator"],
        "export_sha256": model.stamp["export"]["sha256"],
        "sources": model.stamp["sources"],
        "view": view,
        "theme": theme["name"],
        "layout": diagram.engine,
    }
    root = {
        "xmlns": "http://www.w3.org/2000/svg",
        "width": f"{_f(width)}pt",
        "height": f"{_f(height)}pt",
        "viewBox": f"0 0 {_f(width)} {_f(height)}",
        "font-family": theme["font"],
        "data-view": view,
        "data-kind": diagram.kind,
        "data-theme": theme["name"],
    }
    out = [_el("svg", root)[:-2] + ">"]
    out.append(_el("title", {}, diagram.title))
    out.append(_el("metadata", {}, json.dumps(meta, sort_keys=True)))
    out.append(f"<style>{css(theme)}</style>")
    out.append(markers(theme))
    tab = text_width(diagram.title, 8, True) + 12
    out.append(_el("rect", {"class": "bg", "width": "100%", "height": "100%"}))
    out.append('<g class="view-frame">')
    out.append(
        _el("rect", {"class": "fr", "x": 0.5, "y": 0.5, "width": width - 1, "height": height - 1})
    )
    out.append(_el("path", {"class": "fr", "d": f"M.5,14 H{_f(tab)} L{_f(tab + 5)},9 V.5"}))
    out.append(_el("text", {"class": "ttl", "x": 5, "y": 10}, diagram.title))
    out.append("</g>")
    out.append(f'<g transform="translate({_f(ox)},{_f(oy)})">')
    for top in diagram.roots:
        for node in top.walk():
            out.append(_svg_node(node, model, theme))
    for k, edge in enumerate(diagram.edges):
        out.append(_svg_edge(edge, k, model, float(theme["edge_radius"])))
    if diagram.junctions:
        out.append('<g class="junctions">')
        for x, y in diagram.junctions:
            kind = next((e.kind for e in diagram.edges if _passes(e, (x, y))), "binding")
            out.append(
                f'<g class="{kind}">'
                + _el("circle", {"class": "jn", "cx": x, "cy": y, "r": 1.6})
                + "</g>"
            )
        out.append("</g>")
    out.append("</g>")
    if legend:
        y = oy + diagram.height + MARGIN + 6
        out.append('<g class="legend">')
        for k, (sample, text, indent) in enumerate(legend):
            x = ox + column * (k // rows)
            row_y = y + 12 * (k % rows)
            out.append(sample.format(x=_f(x), y=_f(row_y), y2=_f(row_y + 4), x2=_f(x + 20)))
            out.append(_el("text", {"class": "lb", "x": x + indent, "y": row_y + 6.5}, text))
        out.append("</g>")
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _passes(edge: Edge, p: tuple[float, float]) -> bool:
    return any(
        min(a[0], b[0]) - 0.02 <= p[0] <= max(a[0], b[0]) + 0.02
        and min(a[1], b[1]) - 0.02 <= p[1] <= max(a[1], b[1]) + 0.02
        for a, b in zip(edge.points, edge.points[1:], strict=False)
    )


def _swatch(family_name: str, cls: str, rx: float) -> str:
    return (
        f'<g class="f-{family_name}"><rect class="{cls}" x="{{x}}" y="{{y}}" width="20" '
        f'height="9" rx="{_f(rx)}"/></g>'
    )


def _legend_entries(
    diagram: Diagram, model: Model, config: dict[str, Any], theme: Theme
) -> list[tuple[str, str, float]]:
    """Samples and texts for what this view uses: the element families (when the theme
    colours them), the metadata mappings, and the edge kinds."""
    entries: list[tuple[str, str, float]] = []
    mappings = config.get("mappings", [])
    nodes = [n for root in diagram.roots for n in root.walk()]
    if theme.get("family_legend"):
        by_family: dict[str, list[Node]] = {}
        for n in nodes:
            if not n.style.family and not n.shape:
                by_family.setdefault(family(n), []).append(n)
        for name in FAMILY_NAMES:
            members = by_family.get(name, [])
            if not members:
                continue
            kinds = sorted({model.keyword(n.element) for n in members}, key=len, reverse=True)
            usage = next((n for n in members if not n.definition), None)
            cls = "bx" if usage else "bx def"
            rx = float(theme["radius"]) if usage else 0.0
            text = f"{FAMILY_NAMES[name]}: {', '.join(kinds)}"
            entries.append((_swatch(name, cls, rx), text, 34.0))
    for index in diagram.legend:
        look = mappings[index].get("style", {})
        drawn = [k for k in ("dash", "fill", "pill", "keyword") if look.get(k)]
        if not drawn and not theme.get("family_legend"):
            continue  # it only sets a family, and this theme does not colour families
        fam = str(look.get("family") or "neutral")
        cls = "bx" + (" dash" if look.get("dash") else "") + (" mark" if look.get("fill") else "")
        sample = ""
        if look.get("dash") or look.get("fill") or look.get("family") or not look.get("pill"):
            sample = _swatch(fam, cls, float(theme["radius"]))
        if look.get("pill"):  # the pill as drawn, every {field} shown as "n"
            text = str(look["pill"]).format_map(_Placeholder())
            width = text_width(text, PIN_TEXT) + 6
            pill = _pill(0, 0, width, 9, text).replace("{", "{{").replace("}", "}}")
            at = 24.0 if sample else 0.0  # after the box sample, when there is one
            sample += f'<g transform="translate({{x}},{{y}})"><g transform="translate({_f(at)},0)">'
            sample += f"{pill}</g></g>"
            indent = max(34.0, at + width + 10)
        else:
            indent = 34.0
        entries.append((sample, str(mappings[index]["legend"]), indent))
    shapes = {n.shape for n in nodes if n.shape}
    for pair, text in (
        (("start", "done"), "start, done"),
        (("decision", "merge"), "decision, merge"),
        (("fork", "join"), "fork, join"),
    ):
        present = [s for s in pair if s in shapes]
        if present:
            sample = LEGEND_SHAPES[pair[0]].replace("{", "{{").replace("}", "}}")
            entries.append(
                (
                    f'<g class="f-behaviour" transform="translate({{x}},{{y}})">{sample}</g>',
                    text,
                    34.0,
                )
            )
    used = {e.kind for e in diagram.edges}
    guarded = any(e.kind == "succession" and e.label for e in diagram.edges)
    for kind, text in NOTATION.items():
        if kind == "succession" and guarded:
            text += "; [guard] on a decision's branch"
        if kind in used:
            cls = "ln dash" if kind == "succession" else "ln"
            extra = f' {MARKED[kind]}="url(#m-{kind})"' if kind in MARKED else ""
            entries.append(
                (
                    f'<g class="{kind}"><path class="{cls}" d="M{{x}},{{y2}} H{{x2}}"{extra}/></g>',
                    text,
                    34.0,
                )
            )
    return entries


LEGEND_SHAPES = {  # small samples of the control nodes, 20 x 9
    "start": '<circle class="solid" cx="4.5" cy="4.5" r="4"/>'
    '<circle class="ring" cx="15" cy="4.5" r="4.5"/>'
    '<circle class="solid" cx="15" cy="4.5" r="2.2"/>',
    "decision": '<path class="bx" d="M4.5,0 L9,4.5 L4.5,9 L0,4.5 z"/>'
    '<path class="bx" d="M15.5,0 L20,4.5 L15.5,9 L11,4.5 z"/>',
    "fork": '<rect class="solid" x="0" y="3" width="20" height="3.5" rx="1"/>',
}


def _shape(node: Node) -> str:
    """A control node: start (a dot), done (a ring around a dot), decision and merge (a
    diamond), fork and join (a bar)."""
    x0, y0, w, h = node.x, node.y, node.w, node.h
    cx, cy = x0 + w / 2, y0 + h / 2
    if node.shape == "start":
        return _el("circle", {"class": "solid", "cx": cx, "cy": cy, "r": w / 2})
    if node.shape == "done":
        ring = _el("circle", {"class": "ring", "cx": cx, "cy": cy, "r": w / 2})
        return ring + _el("circle", {"class": "solid", "cx": cx, "cy": cy, "r": w / 2 - 2.6})
    if node.shape in ("decision", "merge"):
        d = f"M{_f(cx)},{_f(y0)} L{_f(x0 + w)},{_f(cy)} L{_f(cx)},{_f(y0 + h)} L{_f(x0)},{_f(cy)} z"
        return _el("path", {"class": "bx", "d": d})
    return _el("rect", {"class": "solid", "x": x0, "y": y0, "width": w, "height": h, "rx": 1})


def _svg_node(node: Node, model: Model, theme: Theme) -> str:
    e = node.element
    if node.shape:
        attrs = {
            "id": "pv-" + str(e["@id"]).replace("::", "-"),
            "class": f"node control {node.shape} f-{family(node)}",
        }
        if e.get("declaredName"):
            attrs["data-element"] = str(e.get("qualifiedName") or e["declaredName"])
        return _el("g", attrs)[:-2] + ">" + _shape(node) + "</g>"
    attrs = {
        "id": "pv-" + e["@id"],
        "class": "node " + model.keyword(e).replace(" ", "-") + " f-" + family(node),
        "data-element": str(e.get("qualifiedName") or model.name(e)),
    }
    if model.short(e):
        attrs["data-short-name"] = model.short(e)
    for key, value in sorted(node.style.data.items()):
        attrs["data-" + key] = value
    parts = [_el("g", attrs)[:-2] + ">"]
    tip = [x for x in [model.doc(e), *node.style.tooltip] if x.strip()]
    if tip:
        parts.append(_el("title", {}, " — ".join(tip)))
    cls = (
        "bx"
        + (" def" if node.definition else "")
        + (" ctr" if node.children or node.frame else "")
        + (" dash" if node.style.dash else "")
        + (" mark" if node.style.fill else "")
    )
    rx = 0 if node.definition else float(theme["radius"])
    if theme.get("shadow") and not (node.children or node.frame):
        shade = {"class": "sh", "x": node.x + 0.6, "y": node.y + 0.8, "width": node.w}
        parts.append(_el("rect", {**shade, "height": node.h, "rx": rx}))
    box = {"class": cls, "x": node.x, "y": node.y, "width": node.w, "height": node.h}
    parts.append(_el("rect", {**box, "rx": rx}))
    left = bool(node.frame or node.children)
    tx = node.x + PAD if left else node.x + node.w / 2
    anchor = {} if left else {"text-anchor": "middle"}
    y = node.y + node.text_dy + PAD + SMALL  # text_dy: a row of pin labels above the name
    parts.append(_el("text", {"class": "kw", "x": tx, "y": y, **anchor}, node.keyword))
    y += NAME * 1.2
    for line in node.lines:
        parts.append(_el("text", {"class": "nm", "x": tx, "y": y, **anchor}, line))
        y += NAME * 1.25
    px = node.x + node.w - 3
    for pill in node.style.pills:
        pw = text_width(pill, PIN_TEXT) + 6
        parts.append(_pill(px - pw, node.y + node.text_dy + 2.5, pw, 9, pill))
        px -= pw + 2
    y = node.y + node.text_dy + PAD + SMALL * 1.25 + NAME * 1.25 * len(node.lines) + PAD - 1
    cx = node.x + node.w / 2
    for title, rows in node.compartments:
        parts.append(
            _el("line", {"class": "sep", "x1": node.x, "x2": node.x + node.w, "y1": y, "y2": y})
        )
        y += 4 + SMALL
        parts.append(_el("text", {"class": "ct", "x": cx, "y": y, "text-anchor": "middle"}, title))
        y += SMALL * 0.3
        for row in rows:
            y += ROW_H
            parts += _svg_row(node, row, y)
    for pin in node.pins:
        r = pin.rect()
        parts.append(
            _el("rect", {"class": "pin", "x": r[0], "y": r[1], "width": PIN, "height": PIN})
        )
        lr = _pin_label_rect(pin)
        parts.append(_el("text", {"class": "lb", "x": lr[0], "y": lr[3] - 1.5}, pin.label))
    parts.append("</g>")
    return "".join(parts)


def _pill(x: float, y: float, w: float, h: float, text: str) -> str:
    rect = _el("rect", {"class": "pill", "x": x, "y": y, "width": w, "height": h, "rx": h / 2})
    label = _el(
        "text", {"class": "pl", "x": x + w / 2, "y": y + h - 1.6, "text-anchor": "middle"}, text
    )
    return rect + label


def _svg_row(node: Node, row: Row, y: float) -> list[str]:
    keywords = " ".join(f"«{k}»" for k in row.style.keywords)
    text = (keywords + " " if keywords else "") + row.text
    width = text_width(text, SMALL)
    band = {"x": node.x + PAD - 2, "y": y - SMALL - 1, "width": width + 4, "height": SMALL + 3.5}
    out = []
    if row.style.fill:
        out.append(_el("rect", {"class": "rowfill", **band}))
    if row.style.dash:
        out.append(_el("rect", {"class": "rowbox", **band, "rx": 1.5}))
    out.append(
        _el(
            "text",
            {"class": "rw", "id": "pv-" + row.element["@id"], "x": node.x + PAD, "y": y},
            text,
        )
    )
    x = node.x + PAD + width + 6
    for pill in row.style.pills:
        pw = text_width(pill, PIN_TEXT) + 6
        out.append(_pill(x, y - SMALL, pw, 8.5, pill))
        x += pw + 2
    return out


def _svg_edge(edge: Edge, k: int, model: Model, radius: float) -> str:
    attrs = {"id": f"pv-edge-{k}", "class": f"edge {edge.kind}"}
    if edge.element is not None:
        name = edge.element.get("qualifiedName") or model.name(edge.element) or edge.element["@id"]
        attrs["data-element"] = str(name)
    line = {
        "class": "ln dash" if edge.kind == "succession" else "ln",
        "d": _path(edge.points, radius),
    }
    if edge.kind in MARKED:
        line[MARKED[edge.kind]] = f"url(#m-{edge.kind})"
    parts = [_el("g", attrs)[:-2] + ">", _el("path", line)]
    if edge.label and edge.label_rect:
        r = edge.label_rect
        box = {"class": "lbg", "x": r[0], "y": r[1], "width": r[2] - r[0], "height": r[3] - r[1]}
        parts.append(_el("rect", box))
        texts = edge.label_lines or [edge.label]
        for n, text in enumerate(texts):
            y = r[3] - 2.2 - SMALL * 1.25 * (len(texts) - 1 - n)
            parts.append(_el("text", {"class": "lb", "x": r[0] + 2, "y": y}, text))
    parts.append("</g>")
    return "".join(parts)


def _path(points: list[tuple[float, float]], radius: float) -> str:
    """An orthogonal line, its corners rounded with the theme's radius (never more than half
    of either segment)."""
    if radius <= 0 or len(points) < 3:
        return "M" + " L".join(f"{_f(x)},{_f(y)}" for x, y in points)
    out = [f"M{_f(points[0][0])},{_f(points[0][1])}"]
    for a, b, c in zip(points, points[1:], points[2:], strict=False):
        la = abs(b[0] - a[0]) + abs(b[1] - a[1])
        lc = abs(c[0] - b[0]) + abs(c[1] - b[1])
        r = min(radius, la / 2, lc / 2)
        if r <= 0:
            out.append(f"L{_f(b[0])},{_f(b[1])}")
            continue
        p = (b[0] - (b[0] - a[0]) / la * r, b[1] - (b[1] - a[1]) / la * r)
        q = (b[0] + (c[0] - b[0]) / lc * r, b[1] + (c[1] - b[1]) / lc * r)
        out.append(f"L{_f(p[0])},{_f(p[1])} Q{_f(b[0])},{_f(b[1])} {_f(q[0])},{_f(q[1])}")
    out.append(f"L{_f(points[-1][0])},{_f(points[-1][1])}")
    return " ".join(out)
