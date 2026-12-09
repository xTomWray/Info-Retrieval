"""Orthogonal routing of edges and placement of their labels."""

from __future__ import annotations

import heapq
import math

from prettyview.common import MARGIN, NAME, PAD, PIN, SMALL, Point, Rect, text_width
from prettyview.diagram import Diagram, Edge, Node, Pin, _all_nodes


def _anchor(end: Node | Pin) -> Node:
    return end.owner if isinstance(end, Pin) else end


def _inside(r: Rect, outer: Rect) -> bool:
    return r[0] >= outer[0] and r[1] >= outer[1] and r[2] <= outer[2] and r[3] <= outer[3]


def route(diagram: Diagram) -> None:
    nodes = _all_nodes(diagram)
    outer = diagram.roots[0] if len(diagram.roots) == 1 and diagram.roots[0].children else None
    frame_rect = (
        (outer.x + 3, outer.y + 3, outer.x + outer.w - 3, outer.y + outer.h - 3)
        if outer
        else (-MARGIN, -MARGIN, diagram.width + MARGIN, diagram.height + MARGIN)
    )
    done: list[tuple[Point, Point]] = []
    for n in nodes:  # container borders: a route should not run along them
        if n.children:
            x0, y0, x1, y1 = n.rect()
            done += [
                ((x0, y0), (x1, y0)),
                ((x1, y0), (x1, y1)),
                ((x0, y1), (x1, y1)),
                ((x0, y0), (x0, y1)),
            ]
    ports = _ports(diagram)
    for edge in diagram.edges:
        a, b = _anchor(edge.source), _anchor(edge.target)
        keep = {id(x) for x in a.ancestors() + b.ancestors()}
        blocks = [_grow(n.rect(), MARGIN) for n in nodes if id(n) not in keep]
        for anc in {id(x): x for x in a.ancestors() + b.ancestors() + [a, b]}.values():
            if anc.children and anc not in (a, b):
                blocks.append(_grow(_header_rect(anc), 2))
        for n in nodes:
            for pin in n.pins:  # every pin label, the edge's own too: it sits above its line
                blocks.append(_pin_label_rect(pin))
        best: tuple[float, list[Point]] | None = None
        for (sp, sd), (tp, td) in ports[id(edge)]:
            path = _astar(sp, sd, tp, td, blocks, done, frame_rect)
            if path and (best is None or path[0] < best[0]):
                best = path
        if best is None:
            sp, tp = ports[id(edge)][0][0][0], ports[id(edge)][0][1][0]
            edge.points = [sp, (sp[0], tp[1]), tp]
            diagram.problems.append(f"no route for {edge.kind} {edge.label!r}")
        else:
            edge.points = _simplify(best[1])
        done += list(zip(edge.points, edge.points[1:], strict=False))


def _header_rect(n: Node) -> Rect:
    """The text of a container's header: keyword, name lines and pills."""
    width = (
        max([text_width(n.keyword, SMALL)] + [text_width(t, NAME, True) for t in n.lines]) + 2 * PAD
    )
    return (n.x, n.y, n.x + width, n.y + n.header)


def _grow(r: Rect, m: float) -> Rect:
    return (r[0] - m, r[1] - m, r[2] + m, r[3] + m)


def _ports(diagram: Diagram) -> dict[int, list[tuple[tuple[Point, Point], tuple[Point, Point]]]]:
    """Candidate start and end points for each edge, spread along the side they leave from."""
    choices: dict[int, list[tuple[str, str]]] = {}
    for edge in diagram.edges:
        if isinstance(edge.source, Pin) or isinstance(edge.target, Pin):
            continue
        a, b = edge.source, edge.target
        if a in b.ancestors() or b in a.ancestors():
            choices[id(edge)] = [("right", "right")]
            continue
        acx, acy, bcx, bcy = a.x + a.w / 2, a.y + a.h / 2, b.x + b.w / 2, b.y + b.h / 2
        if diagram.kind == "general":
            choices[id(edge)] = [("bottom", "top")] if bcy > acy else [("top", "bottom")]
        elif b.x >= a.x + a.w:
            choices[id(edge)] = [("right", "left"), ("bottom", "left"), ("top", "left")]
        elif a.x >= b.x + b.w:
            choices[id(edge)] = [("left", "right"), ("bottom", "right"), ("top", "right")]
        elif bcy > acy:
            choices[id(edge)] = [("bottom", "top"), ("right", "right"), ("left", "left")]
        else:
            choices[id(edge)] = [("top", "bottom"), ("right", "right"), ("left", "left")]
        del bcx, acx
    slots: dict[tuple[int, str], list[tuple[float, int, int]]] = {}
    number = {id(e): k for k, e in enumerate(diagram.edges)}
    for edge in diagram.edges:
        for which, end, other in (("s", edge.source, edge.target), ("t", edge.target, edge.source)):
            if isinstance(end, Pin) or id(edge) not in choices:
                continue
            side = choices[id(edge)][0][0 if which == "s" else 1]
            o = _anchor(other)
            key = o.y + o.h / 2 if side in ("left", "right") else o.x + o.w / 2
            k = number[id(edge)]
            slots.setdefault((id(end), side), []).append((key, k, k * 2 + (which == "t")))
    position: dict[int, float] = {}
    for group in slots.values():
        group.sort()
        for k, (_, _, token) in enumerate(group):
            position[token] = (k + 1) / (len(group) + 1)
    out: dict[int, list[tuple[tuple[Point, Point], tuple[Point, Point]]]] = {}
    for edge in diagram.edges:
        if id(edge) not in choices:
            out[id(edge)] = [(_pin_port(edge.source), _pin_port(edge.target))]
            continue
        options = []
        for k, (ss, ts) in enumerate(choices[id(edge)]):
            fs = position.get(number[id(edge)] * 2, 0.5) if k == 0 else 0.5
            ft = position.get(number[id(edge)] * 2 + 1, 0.5) if k == 0 else 0.5
            options.append(
                (_side_port(_anchor(edge.source), ss, fs), _side_port(_anchor(edge.target), ts, ft))
            )
        out[id(edge)] = options
    return out


DIRS = {"left": (-1.0, 0.0), "right": (1.0, 0.0), "top": (0.0, -1.0), "bottom": (0.0, 1.0)}


def _side_port(node: Node, side: str, f: float) -> tuple[Point, Point]:
    x0, y0, x1, y1 = node.rect()
    top = y0 + (node.header if node.children else 0)
    if side in ("left", "right"):
        return ((x0 if side == "left" else x1, top + (y1 - top) * f), DIRS[side])
    return ((x0 + (x1 - x0) * f, y0 if side == "top" else y1), DIRS[side])


def _pin_port(end: Node | Pin) -> tuple[Point, Point]:
    if isinstance(end, Pin):
        outward = end.side == "right"
        if end.frame:
            outward = not outward
        return ((end.x, end.y), DIRS["right" if outward else "left"])
    return _side_port(end, "right", 0.5)


def _astar(
    sp: Point,
    sd: Point,
    tp: Point,
    td: Point,
    blocks: list[Rect],
    done: list[tuple[Point, Point]],
    bounds: Rect,
) -> tuple[float, list[Point]] | None:
    stub = MARGIN + 3
    s1 = (sp[0] + sd[0] * stub, sp[1] + sd[1] * stub)
    t1 = (tp[0] + td[0] * stub, tp[1] + td[1] * stub)
    xs = {s1[0], t1[0], bounds[0], bounds[2]}
    ys = {s1[1], t1[1], bounds[1], bounds[3]}
    for r in blocks:
        xs.update((r[0], r[2]))
        ys.update((r[1], r[3]))
    xs_l, ys_l = sorted(xs), sorted(ys)
    xs.update((a + b) / 2 for a, b in zip(xs_l, xs_l[1:], strict=False))
    ys.update((a + b) / 2 for a, b in zip(ys_l, ys_l[1:], strict=False))
    gx = sorted(x for x in xs if bounds[0] <= x <= bounds[2])
    gy = sorted(y for y in ys if bounds[1] <= y <= bounds[3])
    xi = {x: i for i, x in enumerate(gx)}
    yi = {y: i for i, y in enumerate(gy)}

    def free(p: Point, q: Point) -> bool:
        for r in blocks:
            if p[1] == q[1]:
                if r[1] < p[1] < r[3] and min(p[0], q[0]) < r[2] and max(p[0], q[0]) > r[0]:
                    return False
            elif r[0] < p[0] < r[2] and min(p[1], q[1]) < r[3] and max(p[1], q[1]) > r[1]:
                return False
        return True

    def penalty(p: Point, q: Point) -> float:
        cost = 0.0
        for a, b in done:
            if p[1] == q[1] and a[1] == b[1] and abs(a[1] - p[1]) < 3:
                if min(p[0], q[0]) < max(a[0], b[0]) and max(p[0], q[0]) > min(a[0], b[0]):
                    cost += 60
            elif p[0] == q[0] and a[0] == b[0] and abs(a[0] - p[0]) < 3:
                if min(p[1], q[1]) < max(a[1], b[1]) and max(p[1], q[1]) > min(a[1], b[1]):
                    cost += 60
            elif (p[1] == q[1]) != (a[1] == b[1]):
                h, v = ((p, q), (a, b)) if p[1] == q[1] else ((a, b), (p, q))
                if min(h[0][0], h[1][0]) < v[0][0] < max(h[0][0], h[1][0]) and min(
                    v[0][1], v[1][1]
                ) < h[0][1] < max(v[0][1], v[1][1]):
                    cost += 4
        return cost

    if s1[0] not in xi or s1[1] not in yi or t1[0] not in xi or t1[1] not in yi:
        return None
    start = (xi[s1[0]], yi[s1[1]], sd)
    goal = (xi[t1[0]], yi[t1[1]])
    heap: list[tuple[float, float, int, tuple[int, int, Point], list[Point]]] = []
    counter = 0
    heapq.heappush(heap, (0.0, 0.0, counter, start, [sp, s1]))
    best: dict[tuple[int, int, Point], float] = {}
    while heap:
        _, cost, _, (i, j, d), path = heapq.heappop(heap)
        if (i, j) == goal:
            final = (-td[0], -td[1])
            extra = 0.0 if d == final else 14.0
            return cost + extra, [*path, tp]
        if best.get((i, j, d), math.inf) <= cost:
            continue
        best[(i, j, d)] = cost
        p = (gx[i], gy[j])
        for nd in (d, (d[1], d[0]), (-d[1], -d[0])):
            ni, nj = i + int(nd[0]), j + int(nd[1])
            if not (0 <= ni < len(gx) and 0 <= nj < len(gy)):
                continue
            q = (gx[ni], gy[nj])
            if not free(p, q):
                continue
            step = abs(q[0] - p[0]) + abs(q[1] - p[1]) + (0 if nd == d else 12.0) + penalty(p, q)
            nc = cost + step
            h = abs(gx[ni] - t1[0]) + abs(gy[nj] - t1[1])
            counter += 1
            heapq.heappush(heap, (nc + h, nc, counter, (ni, nj, nd), [*path, q]))
    return None


def _simplify(points: list[Point]) -> list[Point]:
    out: list[Point] = []
    for p in points:
        if out and abs(out[-1][0] - p[0]) < 1e-9 and abs(out[-1][1] - p[1]) < 1e-9:
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            if (abs(a[0] - b[0]) < 1e-9 and abs(b[0] - p[0]) < 1e-9) or (
                abs(a[1] - b[1]) < 1e-9 and abs(b[1] - p[1]) < 1e-9
            ):
                out[-1] = p
                continue
        out.append(p)
    return out


def _overlap(a: Rect, b: Rect, m: float = 0.0) -> bool:
    return a[0] < b[2] - m and b[0] < a[2] - m and a[1] < b[3] - m and b[1] < a[3] - m


def _segment_rect(p: Point, q: Point, m: float = 0.5) -> Rect:
    return (min(p[0], q[0]) - m, min(p[1], q[1]) - m, max(p[0], q[0]) + m, max(p[1], q[1]) + m)


def place_labels(diagram: Diagram) -> None:
    nodes = _all_nodes(diagram)
    taken: list[Rect] = []
    for n in nodes:
        if n.children:
            taken.append(_header_rect(n))
        else:
            taken.append(n.rect())
        for pin in n.pins:
            taken.append(_grow(pin.rect(), 1))
            taken.append(_pin_label_rect(pin))
    segments: list[tuple[Edge | None, tuple[Point, Point]]] = [
        (e, s) for e in diagram.edges for s in zip(e.points, e.points[1:], strict=False)
    ]
    for n in nodes:  # the borders of containers, which a label background would hide
        if n.children:
            x0, y0, x1, y1 = n.rect()
            for border in (
                ((x0, y0), (x1, y0)),
                ((x1, y0), (x1, y1)),
                ((x0, y1), (x1, y1)),
                ((x0, y0), (x0, y1)),
            ):
                segments.append((None, border))
    for edge in diagram.edges:
        if not edge.label:
            continue
        w = text_width(edge.label, SMALL) + 4
        h = SMALL * 1.25 + 1
        own = list(zip(edge.points, edge.points[1:], strict=False))
        order = sorted(
            range(len(own)),
            key=lambda k: (
                -(abs(own[k][0][0] - own[k][1][0]) + abs(own[k][0][1] - own[k][1][1])),
                k,
            ),
        )
        candidates = []
        for k in order:
            p, q = own[k]
            for t in (0.5, 0.35, 0.65, 0.2, 0.8, 0.05, 0.95):
                mx, my = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
                if p[1] == q[1]:
                    candidates += [(mx - w / 2, my - h - 1.5), (mx - w / 2, my + 1.5)]
                else:
                    candidates += [(mx + 3, my - h / 2), (mx - 3 - w, my - h / 2)]
        chosen = None
        for x, y in candidates:
            r = (x, y, x + w, y + h)
            if any(_overlap(r, t) for t in taken):
                continue
            if any(_overlap(r, _segment_rect(*s)) for e, s in segments if e is not edge):
                continue
            chosen = r
            break
        if chosen is None:
            x, y = candidates[0]
            chosen = (x, y, x + w, y + h)
            diagram.problems.append(f"label {edge.label!r} overlaps")
        edge.label_rect = chosen
        taken.append(chosen)


def _pin_label_rect(p: Pin) -> Rect:
    w = text_width(p.label, SMALL)
    h = SMALL * 1.25
    inward = p.side == "left" if p.frame else p.side == "right"
    del inward
    # inside the frame or the action box, beside the pin, above the line that meets it
    x = p.x + PIN if p.side == "left" else p.x - PIN - w
    return (x, p.y - h - 1, x + w, p.y - 1)
