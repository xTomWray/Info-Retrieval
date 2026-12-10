"""The checks a figure must pass: overlaps, crossings, size."""

from __future__ import annotations

from prettyview.common import MARGIN, MIN_TEXT, PAGE_HEIGHT, PAPER, PRESETS, Point, Rect
from prettyview.diagram import Diagram, Edge, Node, _all_nodes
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
    problems = list(diagram.problems) + [f"not drawn: {x}" for x in diagram.omitted]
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
            if abs(p[0] - q[0]) > 1e-6 and abs(p[1] - q[1]) > 1e-6:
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
        for p, q in _segments(edge):
            for n in nodes:
                if n.children and any(_along(p, q, b) for b in _borders(n)):
                    problems.append(f"{edge.kind} {edge.label!r} runs along the border of {_nm(n)}")
    labels = [e.label_rect for e in diagram.edges if e.label_rect]
    for i, r in enumerate(labels):
        for s in labels[i + 1 :]:
            if _overlap(r, s):
                problems.append("edge labels overlap")
    lines: list[tuple[Edge | None, tuple[Point, Point]]] = [
        (e, seg) for e in diagram.edges for seg in _segments(e)
    ]
    lines += [(None, b) for n in nodes if n.children for b in _borders(n)]
    for edge in diagram.edges:
        if not (edge.label and edge.label_rect):
            continue
        r = edge.label_rect
        if any(_overlap(_segment_rect(p, q, 0), r) for _, (p, q) in lines):
            problems.append(f"label {edge.label!r} lies on a line")
        gap = min(_distance(r, p, q) for p, q in _segments(edge))
        if gap > LABEL_GAP:
            problems.append(f"label {edge.label!r} is {gap:.1f} pt from its edge")
    for i, e in enumerate(diagram.edges):
        for f in diagram.edges[i + 1 :]:
            if _shares_end(e, f):
                continue
            for p, q in _segments(e):
                if any(_along(p, q, seg) for seg in _segments(f)):
                    problems.append(f"{e.kind} {e.label!r} and {f.kind} {f.label!r} share a line")
                    break
    if preset:
        width, height = diagram.figure or (diagram.width + 2 * MARGIN, diagram.height)
        if width > PRESETS[preset] + 0.01:
            problems.append(
                f"{width:.0f} pt wide; the {preset} preset allows "
                f"{PRESETS[preset]:.1f} pt without shrinking text below {MIN_TEXT:g} pt"
            )
        if preset in PAPER and height > PAGE_HEIGHT + 0.01:
            problems.append(f"{height:.0f} pt tall; a page allows {PAGE_HEIGHT:.0f} pt")
    return problems


LABEL_GAP = 4.0  # pt: farthest a label may sit from its own edge


def crossings(diagram: Diagram) -> int:
    """Places where two edges cross; edges leaving the same pin or box side do not count."""
    count = 0
    for i, e in enumerate(diagram.edges):
        for f in diagram.edges[i + 1 :]:
            if _shares_end(e, f):
                continue
            for p, q in _segments(e):
                for a, b in _segments(f):
                    if _cross(p, q, a, b):
                        count += 1
    return count


def _segments(edge: Edge) -> list[tuple[Point, Point]]:
    return list(zip(edge.points, edge.points[1:], strict=False))


def _shares_end(e: Edge, f: Edge) -> bool:
    """Two edges of one bundle: they leave or reach the same pin or the same point."""
    ends = {id(e.source), id(e.target)}
    if id(f.source) in ends and not hasattr(f.source, "children"):
        return True
    if id(f.target) in ends and not hasattr(f.target, "children"):
        return True
    return bool(e.points and f.points and {e.points[0], e.points[-1]} & {f.points[0], f.points[-1]})


def _cross(p: Point, q: Point, a: Point, b: Point) -> bool:
    if (p[1] == q[1]) == (a[1] == b[1]):
        return False
    h, v = ((p, q), (a, b)) if p[1] == q[1] else ((a, b), (p, q))
    x, y = v[0][0], h[0][1]
    return min(h[0][0], h[1][0]) < x < max(h[0][0], h[1][0]) and min(v[0][1], v[1][1]) < y < max(
        v[0][1], v[1][1]
    )


def _along(p: Point, q: Point, seg: tuple[Point, Point], tol: float = 1.0) -> bool:
    """Collinear (within tol) and overlapping for more than tol."""
    a, b = seg
    if p[1] == q[1] and a[1] == b[1] and abs(p[1] - a[1]) < tol:
        lo, hi = max(min(p[0], q[0]), min(a[0], b[0])), min(max(p[0], q[0]), max(a[0], b[0]))
        return hi - lo > tol
    if p[0] == q[0] and a[0] == b[0] and abs(p[0] - a[0]) < tol:
        lo, hi = max(min(p[1], q[1]), min(a[1], b[1])), min(max(p[1], q[1]), max(a[1], b[1]))
        return hi - lo > tol
    return False


def _borders(n: Node) -> list[tuple[Point, Point]]:
    x0, y0, x1, y1 = n.rect()
    return [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x0, y1), (x1, y1)), ((x0, y0), (x0, y1))]


def _distance(r: Rect, p: Point, q: Point) -> float:
    """Gap between a rectangle and a segment (0 when they touch)."""
    s = _segment_rect(p, q, 0)
    dx = max(s[0] - r[2], r[0] - s[2], 0.0)
    dy = max(s[1] - r[3], r[1] - s[3], 0.0)
    return float((dx * dx + dy * dy) ** 0.5)


def _nm(n: Node) -> str:
    return n.lines[0] if n.lines else n.keyword
