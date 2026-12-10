"""Orthogonal routing of edges and placement of their labels.

Each edge leaves and reaches a box on the sides that face each other; parallel edges on one
side are spread evenly; edges that share a pin may share a line (a trunk, with a junction dot
where they part). A route is the cheapest path on a grid through the gaps between boxes, where
a bend, a crossing and running along another line all cost extra. A label sits beside the
middle of its edge's longest straight segment, touching no line.
"""

from __future__ import annotations

import heapq
import math

from prettyview.common import MARGIN, NAME, PAD, PIN, SMALL, Point, Rect, text_width
from prettyview.diagram import Diagram, Edge, Node, Pin, _all_nodes

CLEAR = MARGIN  # a line passes a box at least this far from it
STUB = MARGIN + 3  # a line leaves its box straight for this long
BEND = 24.0  # cost of a bend, in pt of length
CROSS = 400.0  # cost of crossing another edge: worth a detour of this length
ALONG = 1000.0  # cost of running along another edge or a container border: worse than a crossing
OTHER_SIDE = 40.0  # cost of leaving by a side that does not face the other end
SPACING = 10.0  # between parallel lines on one side of a box
LABEL_GAP = 1.5  # between a label and its line
GREED = 1.6  # weight of the A* heuristic

Segment = tuple[Point, Point]
Band = tuple[float, float, float, float]  # a line: its band across (lo, hi) and its extent along


def _anchor(end: Node | Pin) -> Node:
    return end.owner if isinstance(end, Pin) else end


def _inside(r: Rect, outer: Rect) -> bool:
    return r[0] >= outer[0] and r[1] >= outer[1] and r[2] <= outer[2] and r[3] <= outer[3]


def _borders(n: Node) -> list[Segment]:
    x0, y0, x1, y1 = n.rect()
    return [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x0, y1), (x1, y1)), ((x0, y0), (x0, y1))]


def _groups(edges: list[Edge]) -> list[int]:
    """Edges that share a pin form a group: they may share a line."""
    parent = list(range(len(edges)))

    def find(k: int) -> int:
        while parent[k] != k:
            k = parent[k]
        return k

    first: dict[int, int] = {}
    for k, e in enumerate(edges):
        for end in (e.source, e.target):
            if isinstance(end, Pin):
                if id(end) in first:
                    a, b = find(k), find(first[id(end)])
                    parent[max(a, b)] = min(a, b)
                else:
                    first[id(end)] = k
    return [find(k) for k in range(len(edges))]


def route(diagram: Diagram, thorough: bool = True) -> None:
    """Route the edges in a few orders (shortest first, longest first, as declared) and keep
    the result that crosses least, then bends least, then is shortest."""
    best: tuple[tuple[int, int, float], list[list[Point]], list[Point], list[str]] | None = None
    problems = list(diagram.problems)
    for order_by in ("short", "long", "model"):
        diagram.problems = list(problems)
        _route(diagram, order_by, passes=2 if thorough else 1)
        group = _groups(diagram.edges)
        shapes = [_shape(e.points) for e in diagram.edges]
        score = (
            sum(_crossings_of(k, diagram.edges, group) for k in range(len(diagram.edges))) // 2,
            sum(b for b, _ in shapes),
            round(sum(length for _, length in shapes), 2),
        )
        if best is None or score < best[0]:
            best = (score, [e.points for e in diagram.edges], diagram.junctions, diagram.problems)
        if score[0] == 0 or not thorough:  # nothing crosses: the other orders cannot do better
            break
    assert best is not None
    for edge, points in zip(diagram.edges, best[1], strict=True):
        edge.points = points
    diagram.junctions, diagram.problems = best[2], best[3]


def _route(diagram: Diagram, order_by: str, passes: int = 2) -> None:
    """Route every edge in the given order; then reroute each edge that crosses another (with
    the edges branching off it), all others in place, and keep the new routes when they cross
    less (rip-up and reroute)."""
    nodes = _all_nodes(diagram)
    edges = diagram.edges
    outer = diagram.roots[0] if len(diagram.roots) == 1 and diagram.roots[0].children else None
    frame_rect = (
        (outer.x + 3, outer.y + 3, outer.x + outer.w - 3, outer.y + outer.h - 3)
        if outer
        else (-MARGIN, -MARGIN, diagram.width + MARGIN, diagram.height + MARGIN)
    )
    group = _groups(edges)
    borders: list[tuple[Point, Point, int]] = [
        (p, q, -1) for n in nodes if n.children for p, q in _borders(n)
    ]
    labels = [_pin_label_rect(pin) for n in nodes for pin in n.pins]
    ports = _ports(diagram)

    def estimate(k: int) -> float:
        (sp, _), (tp, _) = ports[k][0]
        return abs(sp[0] - tp[0]) + abs(sp[1] - tp[1])

    if order_by == "short":
        order = sorted(range(len(edges)), key=lambda k: (estimate(k), k))
    elif order_by == "long":
        order = sorted(range(len(edges)), key=lambda k: (-estimate(k), k))
    else:
        order = list(range(len(edges)))
    stubs: list[tuple[int, tuple[Point, Point, int]]] = []  # where each line must leave a pin
    for k, edge in enumerate(edges):
        for end, (point, direction) in zip((edge.source, edge.target), ports[k][0], strict=True):
            if isinstance(end, Pin):
                tip = (point[0] + direction[0] * STUB, point[1] + direction[1] * STUB)
                stubs.append((k, (point, tip, group[k])))
    junction: dict[int, Point] = {}
    onto: dict[int, int] = {}  # edge -> the edge whose line it branches from

    def attempt(k: int, others: list[int]) -> tuple[list[Point], Point | None, int | None]:
        edge = edges[k]
        a, b = _anchor(edge.source), _anchor(edge.target)
        keep = {id(x) for x in a.ancestors() + b.ancestors()}
        blocks = [_grow(n.rect(), CLEAR) for n in nodes if id(n) not in keep]
        for anc in {id(x): x for x in a.ancestors() + b.ancestors()}.values():
            if anc.children:
                blocks.append(_grow(_header_rect(anc), 2))
        blocks += labels
        done = borders + [
            (p, q, group[j])
            for j in others
            for p, q in zip(edges[j].points, edges[j].points[1:], strict=False)
        ]
        done += [stub for j, stub in stubs if j != k and group[j] != group[k]]
        siblings = [j for j in others if group[j] == group[k]]
        joined = _join_trunk(edge, siblings, edges, ports[k][0], blocks, done, frame_rect, group[k])
        if joined is not None:
            return joined
        best: tuple[float, list[Point]] | None = None
        for index, ((sp, sd), (tp, td)) in enumerate(ports[k]):  # each pair of sides apart
            path = _astar(sp, sd, tp, td, blocks, done, frame_rect, group[k])
            if path and (best is None or path[0] + OTHER_SIDE * (index > 0) < best[0]):
                best = (path[0] + OTHER_SIDE * (index > 0), path[1])
        if best is None:
            sp, tp = ports[k][0][0][0], ports[k][0][1][0]
            diagram.problems.append(f"no route for {edge.kind} {edge.label!r}")
            return [sp, (sp[0], tp[1]), tp], None, None
        return _simplify(best[1]), None, None

    def settle(k: int, result: tuple[list[Point], Point | None, int | None]) -> None:
        points, meet, trunk = result
        snapped: list[Point] = []
        for x, y in points:  # rounded, and level with the previous point when within 0.001
            x, y = round(x, 4), round(y, 4)
            if snapped:
                px, py = snapped[-1]
                x = px if abs(x - px) < 1e-3 else x
                y = py if abs(y - py) < 1e-3 else y
            snapped.append((x, y))
        edges[k].points = snapped
        junction.pop(k, None)
        onto.pop(k, None)
        if meet is not None and trunk is not None:
            junction[k] = (round(meet[0], 2), round(meet[1], 2))
            onto[k] = trunk

    routed: list[int] = []
    for k in order:
        settle(k, attempt(k, routed))
        routed.append(k)

    def hanging(k: int) -> list[int]:
        """The edges that branch off k, directly or through other branches, in route order."""
        out: list[int] = []
        for j in order:
            chain, seen = j, set()
            while chain in onto and chain not in seen:
                seen.add(chain)
                chain = onto[chain]
                if chain == k:
                    out.append(j)
                    break
        return out

    for _ in range(passes):
        for k in order:
            if not _crossings_of(k, edges, group):
                continue
            moved = [k, *hanging(k)]
            rest = [j for j in order if j not in moved]

            def quality(moved: list[int] = moved) -> tuple[int, int, float]:
                shapes = [_shape(edges[j].points) for j in moved]
                return (
                    sum(_crossings_of(j, edges, group) for j in moved),
                    sum(b for b, _ in shapes),
                    round(sum(length for _, length in shapes), 2),
                )

            before = quality()
            saved = {j: (edges[j].points, junction.get(j), onto.get(j)) for j in moved}
            for j in moved:
                edges[j].points = []
            placed = list(rest)
            for j in moved:
                settle(j, attempt(j, placed))
                placed.append(j)
            if quality() >= before:
                for j in moved:
                    settle(j, saved[j])
    diagram.junctions = sorted(set(junction.values()))


def _crossings_of(k: int, edges: list[Edge], group: list[int]) -> int:
    own = list(zip(edges[k].points, edges[k].points[1:], strict=False))
    return sum(
        1
        for j, e in enumerate(edges)
        if j != k and group[j] != group[k]
        for a, b in zip(e.points, e.points[1:], strict=False)
        for p, q in own
        if _crosses(p, q, a, b)
    )


def _shape(points: list[Point]) -> tuple[int, float]:
    """Bends, then length: the smaller the better."""
    length = sum(
        abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in zip(points, points[1:], strict=False)
    )
    return max(0, len(points) - 2), round(length, 2)


def _header_rect(n: Node) -> Rect:
    """The text of a container's header: keyword, name lines and pills."""
    width = (
        max([text_width(n.keyword, SMALL)] + [text_width(t, NAME, True) for t in n.lines]) + 2 * PAD
    )
    return (n.x, n.y, n.x + width, n.y + n.header)


def _grow(r: Rect, m: float) -> Rect:
    return (r[0] - m, r[1] - m, r[2] + m, r[3] + m)


def _lifted(a: Node, b: Node) -> tuple[Node, Node]:
    """a and b, or their ancestors that are children of the same box."""
    chain_a, chain_b = [a, *a.ancestors()], [b, *b.ancestors()]
    ids_b = {id(x) for x in chain_b}
    for k, x in enumerate(chain_a):
        if id(x) in ids_b:
            la = chain_a[k - 1] if k else x
            lb = chain_b[[id(y) for y in chain_b].index(id(x)) - 1] if id(x) != id(b) else x
            return la, lb
    return chain_a[-1], chain_b[-1]


def _facing(a: Node, b: Node, vertical_only: bool) -> list[tuple[str, str]]:
    """The sides of a and b that face each other, then the next best pair."""
    la, lb = _lifted(a, b)
    A, B = la.rect(), lb.rect()
    gx = max(B[0] - A[2], A[0] - B[2])
    gy = max(B[1] - A[3], A[1] - B[3])
    down = (B[1] + B[3]) > (A[1] + A[3])
    right = (B[0] + B[2]) > (A[0] + A[2])
    vertical = ("bottom", "top") if down else ("top", "bottom")
    horizontal = ("right", "left") if right else ("left", "right")
    if vertical_only:
        return [vertical]
    return [horizontal, vertical] if gx >= gy else [vertical, horizontal]


def _backwards(a: Node, b: Node) -> bool:
    """A succession back to an earlier step: its target lies wholly above or wholly to the
    left of its source."""
    la, lb = _lifted(a, b)
    return lb.y + lb.h <= la.y or (lb.x + lb.w <= la.x and not lb.y >= la.y + la.h)


def _side_range(node: Node, side: str) -> tuple[float, float]:
    x0, y0, x1, y1 = node.rect()
    if node.shape:  # a control node: lines meet its tip, or spread along a fork's bar
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        bar = node.shape in ("fork", "join")
        if side in ("left", "right"):
            return (y0 + 3, y1 - 3) if bar and node.h > node.w else (cy, cy)
        return (x0 + 3, x1 - 3) if bar and node.w > node.h else (cx, cx)
    if side in ("left", "right"):
        if node.pins:  # an action's pins are below its header: other lines meet it above them
            return y0 + 6, y0 + node.header - 4
        if node.children:
            return y0 + node.header + 2, y1 - 6
        return y0 + 6, y1 - 6
    across = [p for p in node.pins if p.side == side]
    if across:  # pins on this side (a top-down layout): other lines meet the other end
        if side in node.pins_right:
            hi = min(
                [min(_pin_label_rect(p)[0], p.x - PIN) for p in across] + [x0 + 0.4 * (x1 - x0)]
            )
            hi -= 6
            return (x0 + 6, hi) if hi > x0 + 6 else (x0 + 6, x0 + 6)
        lo = max([_pin_label_rect(p)[2] for p in across] + [x0 + 0.6 * (x1 - x0)]) + 6
        return (lo, x1 - 6) if lo < x1 - 6 else (x1 - 6, x1 - 6)
    if side == "top" and node.children:
        return _header_rect(node)[2] + 8, x1 - 6
    return x0 + 6, x1 - 6


def _ports(diagram: Diagram) -> list[list[tuple[tuple[Point, Point], tuple[Point, Point]]]]:
    """Start and end points (with directions) to try for each edge, the facing pair first;
    lines on one side of a box are spread evenly, a bundle between two boxes kept straight."""
    edges = diagram.edges
    choices: dict[int, list[tuple[str, str]]] = {}
    for k, edge in enumerate(edges):
        if isinstance(edge.source, Pin) and isinstance(edge.target, Pin):
            continue
        a, b = _anchor(edge.source), _anchor(edge.target)
        if a in b.ancestors() or b in a.ancestors():
            choices[k] = [("right", "right")]
        elif edge.kind == "succession" and _backwards(a, b):
            la, lb = _lifted(a, b)
            up = lb.y + lb.h <= la.y  # a loop upwards goes round the right; leftwards, below
            choices[k] = (
                [("right", "right"), ("left", "left")]
                if up
                else [
                    ("bottom", "bottom"),
                    ("top", "top"),
                ]
            )
        else:
            choices[k] = _facing(a, b, diagram.kind == "general")
    _relieve(edges, choices)
    _fan_tips(edges, choices)
    slots: dict[tuple[int, str], list[tuple[float, int, str]]] = {}
    for k, pair in choices.items():
        edge = edges[k]
        for which, end, other, side in (
            ("s", edge.source, edge.target, pair[0][0]),
            ("t", edge.target, edge.source, pair[0][1]),
        ):
            if isinstance(end, Pin):
                continue
            slots.setdefault((id(end), side), []).append(
                (_wanted(end, _anchor(other), side), k, which)
            )
    position: dict[tuple[int, str], float] = {}
    nodes = {id(n): n for n in _all_nodes(diagram)}
    for (node_id, side), group in slots.items():
        node = nodes[node_id]
        lo, hi = _side_range(node, side)
        spacing = SPACING
        labelled = sum(1 for _, k, _ in group if edges[k].label)
        if side in ("left", "right") and labelled > 1:  # a label must fit between the lines
            spacing = SMALL * 1.25 + 2 * LABEL_GAP + 1.75
            if not node.shape and not node.pins and not node.children:
                lo, hi = min(lo, node.y + 3), max(hi, node.y + node.h - 3)
        for (k, which), value in _spread(sorted(group), lo, hi, spacing).items():
            position[(k, which)] = value
    out: list[list[tuple[tuple[Point, Point], tuple[Point, Point]]]] = []
    for k, edge in enumerate(edges):
        if k not in choices:
            out.append([(_pin_port(edge.source, edge.target), _pin_port(edge.target, edge.source))])
            continue
        options = []
        for index, (ss, ts) in enumerate(choices[k]):
            ends = []
            for which, end, other, side in (
                ("s", edge.source, edge.target, ss),
                ("t", edge.target, edge.source, ts),
            ):
                if isinstance(end, Pin):
                    ends.append(_pin_port(end, other))
                    continue
                at = position[(k, which)] if index == 0 else _wanted(end, _anchor(other), side)
                ends.append(_side_port(end, side, at))
            options.append((ends[0], ends[1]))
        out.append(options)
    return out


def _fan_tips(edges: list[Edge], choices: dict[int, list[tuple[str, str]]]) -> None:
    """Lines that would share one tip of a decision, merge, fork or join spread over its tips:
    the one most directly across keeps it, the others take the side tips facing their ends."""
    tips: dict[tuple[int, str, int], list[int]] = {}
    for k, pair in choices.items():
        for which, end in ((0, edges[k].source), (1, edges[k].target)):
            if isinstance(end, Node) and end.shape in ("decision", "merge"):
                tips.setdefault((id(end), pair[0][which], which), []).append(k)
    for (_, side, which), ks in tips.items():
        if len(ks) < 2:
            continue
        node = edges[ks[0]].source if which == 0 else edges[ks[0]].target
        assert isinstance(node, Node)
        along = 0 if side in ("top", "bottom") else 1
        centre = (node.x + node.w / 2, node.y + node.h / 2)[along]

        def offset(k: int, which: int = which, along: int = along, centre: float = centre) -> float:
            other = _anchor(edges[k].target if which == 0 else edges[k].source)
            o = (other.x + other.w / 2, other.y + other.h / 2)[along]
            return o - centre

        keep = min(ks, key=lambda k: (abs(offset(k)), k))
        for k in ks:
            if k == keep:
                continue
            if along == 0:
                turn = "right" if offset(k) > 0 else "left"
            else:
                turn = "bottom" if offset(k) > 0 else "top"
            first = choices[k][0]
            new = (turn, first[1]) if which == 0 else (first[0], turn)
            choices[k] = [new, *choices[k]]


def _relieve(edges: list[Edge], choices: dict[int, list[tuple[str, str]]]) -> None:
    """A side of a box with more labelled lines than fit on it gives some up: the edges whose
    other end lies most nearly across from another side take their next best pair of sides."""
    pitch = SMALL * 1.25 + 2 * LABEL_GAP + 1.75
    for _ in range(len(edges)):
        load: dict[tuple[int, str], list[int]] = {}
        for k, pair in choices.items():
            for end, side in ((edges[k].source, pair[0][0]), (edges[k].target, pair[0][1])):
                if not isinstance(end, Pin):
                    load.setdefault((id(end), side), []).append(k)
        nodes = {id(_anchor(e)): _anchor(e) for edge in edges for e in (edge.source, edge.target)}
        moved = False
        for (node_id, side), ks in sorted(load.items(), key=lambda item: (item[0][1], item[1])):
            node = nodes[node_id]
            if node.shape:  # a control node's lines meet at its tip by design
                continue
            room = node.h if side in ("left", "right") else node.w
            labelled = [k for k in ks if edges[k].label and len(choices[k]) > 1]
            if (len(labelled) - 1) * pitch <= room - 6 or not labelled:
                continue
            k = labelled[-1]  # the last declared gives way
            choices[k] = choices[k][1:] + choices[k][:1]
            moved = True
            break
        if not moved:
            return


def _wanted(node: Node, other: Node, side: str) -> float:
    """Where on a side a line to other would go: the middle of the stretch the two boxes
    share across that side, else as near the other box as the side allows."""
    lo, hi = _side_range(node, side)
    olo, ohi = _side_range(other, OPPOSITE[side])
    s0, s1 = max(lo, olo), min(hi, ohi)
    if s1 - s0 >= 4:
        return (s0 + s1) / 2
    return min(max((olo + ohi) / 2, lo), hi)


OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}


def _spread(
    group: list[tuple[float, int, str]], lo: float, hi: float, spacing: float = SPACING
) -> dict[tuple[int, str], float]:
    """Positions along a side: lines wanting the same place are centred on it, spacing apart;
    clusters are then pushed apart and kept within the side."""
    clusters: list[list[tuple[float, int, str]]] = []
    for item in group:
        if clusters and abs(clusters[-1][0][0] - item[0]) < 1e-6:
            clusters[-1].append(item)
        else:
            clusters.append([item])
    places: list[float] = []
    keys: list[tuple[int, str]] = []
    for cluster in clusters:
        start = cluster[0][0] - spacing * (len(cluster) - 1) / 2
        for m, (_, k, which) in enumerate(cluster):
            places.append(start + spacing * m)
            keys.append((k, which))
    step = spacing if len(places) < 2 else min(spacing, (hi - lo) / (len(places) - 1))
    if step < spacing:  # no room on this side (a control node's tip): lines meet, evenly
        return {key: lo + step * m for m, key in enumerate(keys)}
    for m in range(1, len(places)):
        places[m] = max(places[m], places[m - 1] + spacing)
    if places and places[-1] > hi:
        shift = places[-1] - hi
        places = [p - shift for p in places]
    if places and places[0] < lo:
        shift = lo - places[0]
        places = [p + shift for p in places]
    return dict(zip(keys, places, strict=True))


DIRS = {"left": (-1.0, 0.0), "right": (1.0, 0.0), "top": (0.0, -1.0), "bottom": (0.0, 1.0)}


def _side_port(node: Node, side: str, at: float) -> tuple[Point, Point]:
    x0, y0, x1, y1 = node.rect()
    if side in ("left", "right"):
        return ((x0 if side == "left" else x1, at), DIRS[side])
    return ((at, y0 if side == "top" else y1), DIRS[side])


def _pin_port(end: Node | Pin, other: Node | Pin | None = None) -> tuple[Point, Point]:
    if isinstance(end, Pin):
        outward = end.side == "right"
        inside = end.frame or (other is not None and end.owner in _anchor(other).ancestors())
        if end.side in ("top", "bottom"):
            down = (end.side == "bottom") != inside
            return ((end.x, end.y), DIRS["bottom" if down else "top"])
        if end.frame or inside:  # a line from within the box leaves the pin inwards
            outward = not outward
        return ((end.x, end.y), DIRS["right" if outward else "left"])
    return _side_port(end, "right", end.y + end.h / 2)


def _astar(
    sp: Point,
    sd: Point,
    tp: Point,
    td: Point,
    blocks: list[Rect],
    done: list[tuple[Point, Point, int]],
    bounds: Rect,
    group: int,
    trunk: list[Point] | None = None,
    options: list[tuple[tuple[Point, Point], tuple[Point, Point], float]] | None = None,
) -> tuple[float, list[Point]] | None:
    """Cheapest orthogonal path from a port to a port, or (with trunk) from a port to any
    point of an existing line of the same group; returns its cost and its points. With
    options, one search covers several (start port, end port, extra cost) choices."""
    options = options or [((sp, sd), (tp, td), 0.0)]
    s1 = (sp[0] + sd[0] * STUB, sp[1] + sd[1] * STUB)
    t1 = (tp[0] + td[0] * STUB, tp[1] + td[1] * STUB)
    stubs = [
        ((a[0] + ad[0] * STUB, a[1] + ad[1] * STUB), (b[0] + bd[0] * STUB, b[1] + bd[1] * STUB))
        for (a, ad), (b, bd), _ in options
    ]
    xs = {bounds[0], bounds[2], *(p[0] for pair in stubs for p in pair)}
    ys = {bounds[1], bounds[3], *(p[1] for pair in stubs for p in pair)}
    for p in trunk or []:
        xs.add(p[0])
        ys.add(p[1])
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
    others = [(a, b) for a, b, g in done if g != group and g >= 0]

    def free(p: Point, q: Point) -> bool:
        for r in blocks:
            if p[1] == q[1]:
                if r[1] < p[1] < r[3] and min(p[0], q[0]) < r[2] and max(p[0], q[0]) > r[0]:
                    return False
            elif r[0] < p[0] < r[2] and min(p[1], q[1]) < r[3] and max(p[1], q[1]) > r[1]:
                return False
        return True

    def split(segments: list[Segment], tol: float) -> tuple[list[Band], list[Band]]:
        hs = [
            (a[1] - tol, a[1] + tol, min(a[0], b[0]), max(a[0], b[0]))
            for a, b in segments
            if a[1] == b[1]
        ]
        vs = [
            (a[0] - tol, a[0] + tol, min(a[1], b[1]), max(a[1], b[1]))
            for a, b in segments
            if a[0] == b[0]
        ]
        return hs, vs

    border_h, border_v = split([(a, b) for a, b, g in done if g < 0], CLEAR)
    other_h, other_v = split(others, 3.0)
    line_h, line_v = split(others, 0.0)
    memo: dict[tuple[Point, Point], float] = {}

    def cost_of(p: Point, q: Point) -> float:
        key = (p, q) if p <= q else (q, p)
        if key in memo:
            return memo[key]
        cost = abs(q[0] - p[0]) + abs(q[1] - p[1])
        if p[1] == q[1]:  # horizontal
            y, x0, x1 = p[1], min(p[0], q[0]), max(p[0], q[0])
            for lo, hi, a0, a1 in border_h:  # keep clear of a container's border
                if lo < y < hi and min(x1, a1) > max(x0, a0):
                    cost += ALONG
            for lo, hi, a0, a1 in other_h:
                if lo < y < hi and min(x1, a1) > max(x0, a0):
                    cost += ALONG
            for lo, _, a0, a1 in line_v:  # a vertical line at x = lo crossed
                if x0 < lo < x1 and a0 < y < a1:
                    cost += CROSS
        else:
            x, y0, y1 = p[0], min(p[1], q[1]), max(p[1], q[1])
            for lo, hi, a0, a1 in border_v:
                if lo < x < hi and min(y1, a1) > max(y0, a0):
                    cost += ALONG
            for lo, hi, a0, a1 in other_v:
                if lo < x < hi and min(y1, a1) > max(y0, a0):
                    cost += ALONG
            for lo, _, a0, a1 in line_h:
                if y0 < lo < y1 and a0 < x < a1:
                    cost += CROSS
        memo[key] = cost
        return cost

    usable = [
        (o, st)
        for o, st in zip(options, stubs, strict=True)
        if st[0][0] in xi and st[0][1] in yi and (trunk or (st[1][0] in xi and st[1][1] in yi))
    ]
    if not usable:
        return None
    start = (xi[s1[0]], yi[s1[1]], sd) if s1[0] in xi and s1[1] in yi else None
    arrive: dict[tuple[int, int], tuple[Point, Point]] = {}  # goal cell -> its end port
    goals: dict[tuple[int, int], Point] = {}
    if trunk:
        ends = (trunk[0], trunk[-1])

        def clear_of_ends(p: Point) -> bool:
            return all(abs(p[0] - e[0]) + abs(p[1] - e[1]) >= STUB - 0.01 for e in ends)

        for a, b in zip(trunk, trunk[1:], strict=False):
            if a[1] == b[1]:
                cells = [(x, a[1]) for x in gx if min(a[0], b[0]) <= x <= max(a[0], b[0])]
            else:
                cells = [(a[0], y) for y in gy if min(a[1], b[1]) <= y <= max(a[1], b[1])]
            for c in cells:
                if c[0] in xi and c[1] in yi and clear_of_ends(c):
                    goals.setdefault((xi[c[0]], yi[c[1]]), c)
        t1 = trunk[0]
    else:
        for (_, (tq, tqd), _), (_, t_stub) in usable:
            cell = (xi[t_stub[0]], yi[t_stub[1]])
            goals.setdefault(cell, t_stub)
            arrive.setdefault(cell, (tq, tqd))
    gbox = (
        (
            min(p[0] for p in goals.values()),
            min(p[1] for p in goals.values()),
            max(p[0] for p in goals.values()),
            max(p[1] for p in goals.values()),
        )
        if goals
        else (t1[0], t1[1], t1[0], t1[1])
    )
    State = tuple[int, int, Point]
    heap: list[tuple[float, float, int, State]] = []
    counter = 0
    best: dict[State, float] = {}
    parent: dict[State, State | None] = {}
    origin: dict[State, Point] = {}
    for ((sq, sqd), _, extra_cost), (s_stub, _) in usable:
        first = (xi[s_stub[0]], yi[s_stub[1]], sqd)
        if first in parent:
            continue
        parent[first], origin[first] = None, sq
        counter += 1
        heapq.heappush(heap, (extra_cost, extra_cost, counter, first))
    del start
    pushed: dict[State, float] = {}
    passable: dict[tuple[int, int, int, int], bool] = {}

    def walk(state: State) -> list[Point]:
        cells: list[Point] = []
        cur: State | None = state
        while cur is not None:
            cells.append((gx[cur[0]], gy[cur[1]]))
            cur = parent[cur]
        root = state
        while parent[root] is not None:
            root = parent[root]  # type: ignore[assignment]
        return [origin[root], *cells[::-1]]

    while heap:
        _, cost, _, state = heapq.heappop(heap)
        i, j, d = state
        if (i, j) in goals and trunk:
            return cost, walk(state)
        if (i, j) in goals:
            tp, td = arrive[(i, j)]
            final = (-td[0], -td[1])
            extra = (
                0.0 if d == final else BEND if d[0] * final[0] + d[1] * final[1] == 0 else 3 * BEND
            )
            return cost + extra, [*walk(state), tp]
        if best.get(state, math.inf) <= cost:
            continue
        best[state] = cost
        p = (gx[i], gy[j])
        for nd in (d, (d[1], d[0]), (-d[1], -d[0])):
            ni, nj = i + int(nd[0]), j + int(nd[1])
            if not (0 <= ni < len(gx) and 0 <= nj < len(gy)):
                continue
            q = (gx[ni], gy[nj])
            key = (i, j, ni, nj)
            if key not in passable:
                passable[key] = free(p, q)
            if not passable[key]:
                continue
            nc = cost + cost_of(p, q) + (0 if nd == d else BEND)
            nxt = (ni, nj, nd)
            if best.get(nxt, math.inf) <= nc or pushed.get(nxt, math.inf) <= nc:
                continue
            pushed[nxt] = nc
            h = GREED * (  # weighted: a little longer at worst, many fewer states searched
                max(gbox[0] - gx[ni], 0.0, gx[ni] - gbox[2])
                + max(gbox[1] - gy[nj], 0.0, gy[nj] - gbox[3])
            )
            counter += 1
            heapq.heappush(heap, (nc + h, nc, counter, nxt))
            parent[nxt] = state
    return None


def _join_trunk(
    edge: Edge,
    siblings: list[int],
    edges: list[Edge],
    port: tuple[tuple[Point, Point], tuple[Point, Point]],
    blocks: list[Rect],
    done: list[tuple[Point, Point, int]],
    bounds: Rect,
    group: int,
) -> tuple[list[Point], Point | None, int | None] | None:
    """Route an edge that shares a pin with one already routed as a branch of that line:
    from its other end to the nearest point of the line, which becomes a junction."""
    for j in siblings:
        other = edges[j]
        for pin in (edge.source, edge.target):
            if not isinstance(pin, Pin) or pin not in (other.source, other.target):
                continue
            line = other.points if pin is other.source else other.points[::-1]
            if len(line) < 2:
                continue
            start = port[1] if pin is edge.source else port[0]
            found = _astar(
                start[0], start[1], line[0], (0.0, 0.0), blocks, done, bounds, group, trunk=line
            )
            if found is None:
                continue
            path = found[1]
            meet = path[-1]
            prefix = _prefix(line, meet)
            if pin is edge.source:
                return _simplify(prefix + path[::-1][1:]), meet, j
            return _simplify(path + prefix[::-1][1:]), meet, j
    return None


def _prefix(line: list[Point], meet: Point) -> list[Point]:
    """The line from its start up to a point on it."""
    out = [line[0]]
    for a, b in zip(line, line[1:], strict=False):
        if _between(a, meet, b) or meet == a:
            if meet != a:
                out.append(meet)
            return out
        out.append(b)
    return out


def _shared(p: Point, q: Point, a: Point, b: Point, tol: float = 0.01) -> float:
    """Length two segments run along each other (collinear within tol)."""
    if p[1] == q[1] and a[1] == b[1] and abs(p[1] - a[1]) < tol:
        lo, hi = max(min(p[0], q[0]), min(a[0], b[0])), min(max(p[0], q[0]), max(a[0], b[0]))
        return max(0.0, hi - lo)
    if p[0] == q[0] and a[0] == b[0] and abs(p[0] - a[0]) < tol:
        lo, hi = max(min(p[1], q[1]), min(a[1], b[1])), min(max(p[1], q[1]), max(a[1], b[1]))
        return max(0.0, hi - lo)
    return 0.0


def _crosses(p: Point, q: Point, a: Point, b: Point) -> bool:
    if (p[1] == q[1]) == (a[1] == b[1]):
        return False
    h, v = ((p, q), (a, b)) if p[1] == q[1] else ((a, b), (p, q))
    return min(h[0][0], h[1][0]) < v[0][0] < max(h[0][0], h[1][0]) and min(v[0][1], v[1][1]) < h[0][
        1
    ] < max(v[0][1], v[1][1])


def _on(p: Point, segments: list[Segment]) -> bool:
    return any(
        min(a[0], b[0]) - 0.01 <= p[0] <= max(a[0], b[0]) + 0.01
        and min(a[1], b[1]) - 0.01 <= p[1] <= max(a[1], b[1]) + 0.01
        for a, b in segments
    )


def _between(a: Point, m: Point, b: Point) -> bool:
    """m lies on the segment from a to b, beyond a."""
    return (
        min(a[0], b[0]) - 0.01 <= m[0] <= max(a[0], b[0]) + 0.01
        and min(a[1], b[1]) - 0.01 <= m[1] <= max(a[1], b[1]) + 0.01
        and (abs(m[0] - a[0]) + abs(m[1] - a[1])) > 0.01
    )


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
    """Each label beside the middle of its edge's longest straight segment (above a
    horizontal one, beside a vertical one), touching no box, label or line."""
    nodes = _all_nodes(diagram)
    taken: list[Rect] = []
    near: list[tuple[Node, Rect]] = []
    for n in nodes:
        taken.append(_header_rect(n) if n.children else n.rect())
        if (
            n.shape
        ):  # labels keep clear of other edges' control nodes: a type never reads as a guard
            near.append((n, _grow(n.rect(), 8)))
        for pin in n.pins:
            taken.append(_grow(pin.rect(), 1))
            taken.append(_pin_label_rect(pin))
    lines: list[Segment] = [
        s for e in diagram.edges for s in zip(e.points, e.points[1:], strict=False)
    ]
    lines += [b for n in nodes if n.children for b in _borders(n)]
    for edge in diagram.edges:
        if not edge.label:
            continue
        layouts = [[edge.label]]
        words = edge.label.split(" ")
        if len(words) > 1:  # a long label may also go on two lines, broken near its middle
            cut = min(
                range(1, len(words)),
                key=lambda k: abs(len(" ".join(words[:k])) - len(" ".join(words[k:]))),
            )
            layouts.append([" ".join(words[:cut]), " ".join(words[cut:])])
        chosen = None
        first: Rect | None = None
        for text in layouts:
            mine = (_anchor(edge.source), _anchor(edge.target))
            others = taken + [r for n, r in near if n not in mine]
            found, fallback = _label_place(edge, text, others, lines)
            first = first or fallback
            if found is not None:
                chosen, edge.label_lines = found, text
                break
        if chosen is None:
            assert first is not None
            chosen, edge.label_lines = first, layouts[0]
            diagram.problems.append(f"no free place for the label {edge.label!r}")
        edge.label_rect = chosen
        taken.append(chosen)


def _label_place(
    edge: Edge, text: list[str], taken: list[Rect], lines: list[Segment]
) -> tuple[Rect | None, Rect]:
    """The first free place for a label of these lines beside its edge, and the place it would
    take if none is free."""
    w = max(text_width(t, SMALL) for t in text) + 4
    h = SMALL * 1.25 * len(text) + 1
    own = list(zip(edge.points, edge.points[1:], strict=False))

    def length(s: Segment) -> float:
        return abs(s[0][0] - s[1][0]) + abs(s[0][1] - s[1][1])

    def fits(s: Segment) -> bool:
        return length(s) >= (w if s[0][1] == s[1][1] else h) + 2 * STUB

    ranked = sorted(
        range(len(own)),
        key=lambda k: (not fits(own[k]), own[k][0][1] != own[k][1][1], -length(own[k]), k),
    )
    candidates = []
    for k in ranked:
        p, q = own[k]
        for t in (0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8, 0.1, 0.9, 0.05, 0.95):
            mx, my = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
            if p[1] == q[1]:
                candidates += [(mx - w / 2, my - h - LABEL_GAP), (mx - w / 2, my + LABEL_GAP)]
            else:
                candidates += [
                    (mx + LABEL_GAP + 1, my - h / 2),
                    (mx - LABEL_GAP - 1 - w, my - h / 2),
                ]
    for k in ranked:  # then anchored at a segment's ends, running past them
        p, q = own[k]
        if p[1] == q[1]:
            for x0 in (
                p[0] + 2 if q[0] > p[0] else p[0] - 2 - w,
                q[0] - 2 - w if q[0] > p[0] else q[0] + 2,
            ):
                candidates += [(x0, p[1] - h - LABEL_GAP), (x0, p[1] + LABEL_GAP)]
        else:
            for y0 in (
                p[1] + 2 if q[1] > p[1] else p[1] - 2 - h,
                q[1] - 2 - h if q[1] > p[1] else q[1] + 2,
            ):
                candidates += [(p[0] + LABEL_GAP + 1, y0), (p[0] - LABEL_GAP - 1 - w, y0)]
    for x, y in candidates:
        r = (x, y, x + w, y + h)
        if any(_overlap(r, t) for t in taken):
            continue
        if any(_overlap(r, _segment_rect(a, b, 1.0)) for a, b in lines):
            continue
        return r, (candidates[0][0], candidates[0][1], candidates[0][0] + w, candidates[0][1] + h)
    x, y = candidates[0]
    return None, (x, y, x + w, y + h)


def _pin_label_rect(p: Pin) -> Rect:
    w = text_width(p.label, SMALL)
    h = SMALL * 1.25
    if p.side in ("top", "bottom"):  # outside, beside the pin, toward the box's middle
        x = p.x + PIN / 2 + 1.5 if p.side not in p.owner.pins_right else p.x - PIN / 2 - 1.5 - w
        above = (p.side == "top") != p.frame  # a frame's labels are inside it
        y = p.y - PIN / 2 - h if above else p.y + PIN / 2
        return (x, y, x + w, y + h)
    # inside the frame or the action box, beside the pin, above the line that meets it
    x = p.x + PIN if p.side == "left" else p.x - PIN - w
    return (x, p.y - h - 1, x + w, p.y - 1)
