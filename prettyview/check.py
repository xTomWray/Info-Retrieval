"""The checks a figure must pass: overlaps, crossings, size."""

from __future__ import annotations

from prettyview.common import MARGIN, MIN_TEXT, PRESETS
from prettyview.diagram import Diagram, Node, _all_nodes
from prettyview.routing import (
    _anchor,
    _header_rect,
    _inside,
    _overlap,
    _pin_label_rect,
    _segment_rect,
)


def check(diagram: Diagram, preset: str | None) -> list[str]:
    """Overlapping boxes or labels, lines through boxes, text outside its box, size."""
    problems = list(diagram.problems)
    nodes = _all_nodes(diagram)
    for i, a in enumerate(nodes):
        for b in nodes[i + 1 :]:
            if b in a.ancestors() or a in b.ancestors():
                if not _inside(b.rect(), a.rect()) and not _inside(a.rect(), b.rect()):
                    problems.append(f"{_nm(b)} sticks out of {_nm(a)}")
            elif _overlap(a.rect(), b.rect()):
                problems.append(f"boxes overlap: {_nm(a)} / {_nm(b)}")
    for edge in diagram.edges:
        a, b = _anchor(edge.source), _anchor(edge.target)
        keep = {id(a), id(b)} | {id(x) for x in a.ancestors() + b.ancestors()}
        for p, q in zip(edge.points, edge.points[1:], strict=False):
            if p[0] != q[0] and p[1] != q[1]:
                problems.append(f"{edge.kind} {edge.label!r}: segment not orthogonal")
            for n in nodes:
                if id(n) not in keep and _overlap(_segment_rect(p, q, 0), n.rect(), 0.5):
                    problems.append(f"{edge.kind} {edge.label!r} crosses {_nm(n)}")
        for p, q in zip(edge.points, edge.points[1:], strict=False):
            for n in nodes:
                for pin in n.pins:
                    if _overlap(_segment_rect(p, q, 0), _pin_label_rect(pin), 0.5):
                        problems.append(
                            f"{edge.kind} {edge.label!r} crosses the label of pin {pin.name}"
                        )
            for n in nodes:
                if (
                    n.children
                    and n not in (a, b)
                    and _overlap(_segment_rect(p, q, 0), _header_rect(n), 0.5)
                ):
                    problems.append(f"{edge.kind} {edge.label!r} crosses the header of {_nm(n)}")
    labels = [e.label_rect for e in diagram.edges if e.label_rect]
    for i, r in enumerate(labels):
        for s in labels[i + 1 :]:
            if _overlap(r, s):
                problems.append("edge labels overlap")
    if preset:
        width = diagram.width + 2 * MARGIN
        if width > PRESETS[preset] + 0.01:
            problems.append(
                f"{width:.0f} pt wide; the {preset}-column preset allows "
                f"{PRESETS[preset]:.1f} pt without shrinking text below {MIN_TEXT:g} pt"
            )
    return problems


def _nm(n: Node) -> str:
    return n.lines[0] if n.lines else n.keyword
