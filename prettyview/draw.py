"""The SVG: print theme, notation, legend and provenance metadata."""

from __future__ import annotations

import json
from typing import Any

from prettyview.common import (
    FONT_STACK,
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


CSS = (
    "text{fill:#000}.kw{font-size:7px;font-style:italic}.nm{font-size:8px;font-weight:700}"
    ".rw{font-size:7px}.ct{font-size:7px;font-style:italic}.lb{font-size:7px}"
    ".ttl{font-size:8px;font-weight:700}.pl{font-size:7px}"
    ".bx{fill:#fff;stroke:#000;stroke-width:.75}.bx.light{fill:#e6e6e6}"
    ".bx.dash{stroke-dasharray:3 2}.fr{fill:none;stroke:#000;stroke-width:.75}"
    ".sep{stroke:#000;stroke-width:.5}.ln{fill:none;stroke:#000;stroke-width:.6}"
    ".ln.dash{stroke-dasharray:2 1.5}.pin{fill:#fff;stroke:#000;stroke-width:.6}"
    ".pill{fill:#fff;stroke:#000;stroke-width:.5}.lbg{fill:#fff}"
    ".rowbox{fill:none;stroke:#000;stroke-width:.5;stroke-dasharray:2 1.5}.rowfill{fill:#e6e6e6}"
)
MARKERS = (
    '<defs><marker id="fa" viewBox="0 0 8 6" refX="8" refY="3" markerWidth="8" '
    'markerHeight="6" markerUnits="userSpaceOnUse" orient="auto">'
    '<path d="M0,0 L8,3 L0,6 z"/></marker>'
    '<marker id="oa" viewBox="0 0 8 6" refX="8" refY="3" markerWidth="8" markerHeight="6" '
    'markerUnits="userSpaceOnUse" orient="auto">'
    '<path d="M0,0 L8,3 L0,6" fill="none" stroke="#000" stroke-width=".6"/></marker>'
    '<marker id="ht" viewBox="0 0 10 8" refX="10" refY="4" markerWidth="10" markerHeight="8" '
    'markerUnits="userSpaceOnUse" orient="auto">'
    '<path d="M0,0 L10,4 L0,8 z" fill="#fff" stroke="#000" stroke-width=".6"/></marker>'
    '<marker id="fd" viewBox="0 0 12 6" refX="0" refY="3" markerWidth="12" markerHeight="6" '
    'markerUnits="userSpaceOnUse" orient="auto"><path d="M0,3 L6,0 L12,3 L6,6 z"/></marker></defs>'
)
LINE_MARKERS = {
    "composition": "url(#fd)",
    "typing": "url(#ht)",
    "flow": "url(#fa)",
    "succession": "url(#oa)",
}
NOTATION = {  # edge kind -> legend text
    "composition": "composite part (role name)",
    "typing": "defined by",
    "flow": "item flow, labelled with the item type",
    "succession": "succession (then)",
    "binding": "binding connector (=)",
}


def svg(diagram: Diagram, model: Model, config: dict[str, Any]) -> str:
    ox, oy = MARGIN, MARGIN + 16
    legend = _legend_entries(diagram, config)
    legend_h = 12.0 * len(legend) + (6 if legend else 0)
    legend_w = max([34 + text_width(t, SMALL) for _, t in legend] or [0])
    diagram.width = max(diagram.width, legend_w, text_width(diagram.title, 8, True) + 24)
    width = diagram.width + 2 * MARGIN
    height = diagram.height + 16 + 2 * MARGIN + legend_h
    view = str(diagram.view.get("qualifiedName") or model.name(diagram.view))
    meta = {
        "generator": f"PrettyView {__version__}",
        "validator": model.stamp["validator"],
        "export_sha256": model.stamp["export"]["sha256"],
        "sources": model.stamp["sources"],
        "view": view,
    }
    root = {
        "xmlns": "http://www.w3.org/2000/svg",
        "width": f"{_f(width)}pt",
        "height": f"{_f(height)}pt",
        "viewBox": f"0 0 {_f(width)} {_f(height)}",
        "font-family": FONT_STACK,
        "data-view": view,
        "data-kind": diagram.kind,
    }
    out = [_el("svg", root)[:-2] + ">"]
    out.append(_el("title", {}, diagram.title))
    out.append(_el("metadata", {}, json.dumps(meta, sort_keys=True)))
    out.append(f"<style>{CSS}</style>")
    out.append(MARKERS)
    tab = text_width(diagram.title, 8, True) + 12
    out.append(_el("rect", {"width": "100%", "height": "100%", "fill": "#fff"}))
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
            out.append(_svg_node(node, model))
    for k, edge in enumerate(diagram.edges):
        out.append(_svg_edge(edge, k, model))
    out.append("</g>")
    if legend:
        y = oy + diagram.height + MARGIN + 6
        out.append('<g class="legend">')
        for sample, text in legend:
            out.append(sample.format(x=_f(ox), y=_f(y), y2=_f(y + 4), x2=_f(ox + 20)))
            out.append(_el("text", {"class": "lb", "x": ox + 34, "y": y + 6.5}, text))
            y += 12
        out.append("</g>")
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _legend_entries(diagram: Diagram, config: dict[str, Any]) -> list[tuple[str, str]]:
    """Samples and texts for the mappings drawn in this view and the edge kinds it uses."""
    entries = []
    mappings = config.get("mappings", [])
    for index in diagram.legend:
        look = mappings[index].get("style", {})
        cls = "bx" + (" dash" if look.get("dash") else "") + (" light" if look.get("fill") else "")
        sample = ""
        if look.get("dash") or look.get("fill") or not look.get("pill"):
            sample = f'<rect class="{cls}" x="{{x}}" y="{{y}}" width="20" height="9" rx="2"/>'
        if look.get("pill"):  # the pill as drawn, every {field} shown as "n"
            text = str(look["pill"]).format_map(_Placeholder())
            width = text_width(text, PIN_TEXT) + 6
            pill = _pill(0, 0, width, 9, text).replace("{", "{{").replace("}", "}}")
            sample += f'<g transform="translate({{x}},{{y}})">{pill}</g>'
        entries.append((sample, str(mappings[index]["legend"])))
    kinds = {e.kind for e in diagram.edges}
    for kind, text in NOTATION.items():
        if kind in kinds:
            cls = "ln dash" if kind == "succession" else "ln"
            marker = LINE_MARKERS.get(kind)
            end = "marker-start" if kind == "composition" else "marker-end"
            extra = f' {end}="{marker}"' if marker else ""
            entries.append((f'<path class="{cls}" d="M{{x}},{{y2}} H{{x2}}"{extra}/>', text))
    return entries


def _svg_node(node: Node, model: Model) -> str:
    e = node.element
    attrs = {
        "id": "pv-" + e["@id"],
        "class": "node " + model.keyword(e).replace(" ", "-"),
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
    cls = "bx" + (" dash" if node.style.dash else "") + (" light" if node.style.fill else "")
    box = {"class": cls, "x": node.x, "y": node.y, "width": node.w, "height": node.h}
    parts.append(_el("rect", {**box, "rx": 0 if node.definition else 4}))
    left = bool(node.frame or node.children)
    tx = node.x + PAD if left else node.x + node.w / 2
    anchor = {} if left else {"text-anchor": "middle"}
    y = node.y + PAD + SMALL
    parts.append(_el("text", {"class": "kw", "x": tx, "y": y, **anchor}, node.keyword))
    y += NAME * 1.2
    for line in node.lines:
        parts.append(_el("text", {"class": "nm", "x": tx, "y": y, **anchor}, line))
        y += NAME * 1.25
    px = node.x + node.w - 3
    for pill in node.style.pills:
        pw = text_width(pill, PIN_TEXT) + 6
        parts.append(_pill(px - pw, node.y + 2.5, pw, 9, pill))
        px -= pw + 2
    y = node.y + PAD + SMALL * 1.25 + NAME * 1.25 * len(node.lines) + PAD - 1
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


def _svg_edge(edge: Edge, k: int, model: Model) -> str:
    attrs = {"id": f"pv-edge-{k}", "class": f"edge {edge.kind}"}
    if edge.element is not None:
        name = edge.element.get("qualifiedName") or model.name(edge.element) or edge.element["@id"]
        attrs["data-element"] = str(name)
    line = {
        "class": "ln dash" if edge.kind == "succession" else "ln",
        "d": "M" + " L".join(f"{_f(x)},{_f(y)}" for x, y in edge.points),
    }
    if edge.kind in LINE_MARKERS:
        line["marker-start" if edge.kind == "composition" else "marker-end"] = LINE_MARKERS[
            edge.kind
        ]
    parts = [_el("g", attrs)[:-2] + ">", _el("path", line)]
    if edge.label and edge.label_rect:
        r = edge.label_rect
        box = {"class": "lbg", "x": r[0], "y": r[1], "width": r[2] - r[0], "height": r[3] - r[1]}
        parts.append(_el("rect", box))
        parts.append(_el("text", {"class": "lb", "x": r[0] + 2, "y": r[3] - 2.2}, edge.label))
    parts.append("</g>")
    return "".join(parts)
