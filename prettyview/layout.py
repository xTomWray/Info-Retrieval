"""Sizes of boxes and their automatic, deterministic placement."""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable

from prettyview.common import (
    GAP_X,
    GAP_Y,
    NAME,
    PAD,
    PIN,
    PIN_STEP,
    PIN_TEXT,
    ROW_H,
    SMALL,
    Point,
    Rect,
    text_width,
)
from prettyview.common import (
    MARGIN as CLEAR,
)
from prettyview.diagram import Edge, Node, Pin, Row


def _measure(node: Node) -> None:
    """Size of a node without children: keyword, name lines, compartments, pins."""
    if node.shape:
        node.w, node.h = SHAPES[node.shape]
        node.header = 0.0
        return
    widths = [text_width(node.keyword, SMALL)] + [text_width(t, NAME, True) for t in node.lines]
    if node.style.pills:  # the pills sit top right; keep them clear of the centred keyword
        pills = sum(text_width(p, PIN_TEXT) + 8 for p in node.style.pills)
        widths.append(text_width(node.keyword, SMALL) + 2 * pills)
    height = PAD + SMALL * 1.25 + NAME * 1.25 * len(node.lines) + PAD - 1
    for title, rows in node.compartments:
        widths.append(text_width(title, SMALL))
        for row in rows:
            widths.append(_row_width(row))
        height += 4 + SMALL * 1.3 + len(rows) * ROW_H + 3
    node.header = height
    pins_in = [p for p in node.pins if p.side == "left"]
    pins_out = [p for p in node.pins if p.side == "right"]
    node.w = max(widths) + 2 * PAD
    across = [p for p in node.pins if p.side in ("top", "bottom")]
    if across:  # in a top-down layout: inputs on the top side, outputs on the bottom
        for side in ("top", "bottom"):
            spans = [text_width(p.label, SMALL) + PIN + 12 for p in node.pins if p.side == side]
            node.w = max(node.w, sum(spans) + 8)
        bottom = any(p.side == "bottom" for p in node.pins)
        node.h = height + (PIN + 2 if bottom else 0.0)  # pins below the last row of text
    elif node.pins:
        labels = max([text_width(p.label, SMALL) for p in pins_in] or [0]) + max(
            [text_width(p.label, SMALL) for p in pins_out] or [0]
        )
        node.w = max(node.w, labels + 2 * PIN + 16)
        node.h = height + max(len(pins_in), len(pins_out)) * PIN_STEP + 2
    else:
        node.h = height


def _row_width(row: Row) -> float:
    width = text_width(" ".join(f"«{k}»" for k in row.style.keywords) + " " + row.text, SMALL)
    return width + sum(text_width(p, PIN_TEXT) + 10 for p in row.style.pills) + 6


def _ranks(nodes: list[Node], edges: list[tuple[int, int]]) -> list[int]:
    """Longest-path ranks after reversing the back edges found by a depth-first search in
    node order; sources are then pulled next to their nearest successor."""
    n = len(nodes)
    succ: dict[int, list[int]] = {i: [] for i in range(n)}
    for a, b in edges:
        if a != b and b not in succ[a]:
            succ[a].append(b)
    state = [0] * n
    dag: dict[int, set[int]] = {i: set() for i in range(n)}

    def dfs(u: int) -> None:
        state[u] = 1
        for v in succ[u]:
            if state[v] == 1:
                dag[v].add(u)  # back edge, reversed
            else:
                dag[u].add(v)
                if state[v] == 0:
                    dfs(v)
        state[u] = 2

    for i in range(n):
        if state[i] == 0:
            dfs(i)
    for u in range(n):  # a pair joined both ways keeps one direction
        for v in list(dag[u]):
            if u in dag[v] and u > v:
                dag[u].discard(v)
    rank = [0] * n
    for _ in range(n):
        changed = False
        for u in range(n):
            for v in dag[u]:
                if rank[v] < rank[u] + 1:
                    rank[v] = rank[u] + 1
                    changed = True
        if not changed:
            break
    preds = {v: [u for u in range(n) if v in dag[u]] for v in range(n)}
    for u in range(n):
        if not preds[u] and dag[u]:
            rank[u] = min(rank[v] for v in dag[u]) - 1
    low = min(rank) if rank else 0
    return [r - low for r in rank]


def _order(ranks: list[int], edges: list[tuple[int, int]]) -> list[list[int]]:
    layers: dict[int, list[int]] = {}
    for i, r in enumerate(ranks):
        layers.setdefault(r, []).append(i)
    order = [layers[r] for r in sorted(layers)]
    neighbours: dict[int, list[int]] = {i: [] for i in range(len(ranks))}
    for a, b in edges:
        neighbours[a].append(b)
        neighbours[b].append(a)
    for _ in range(4):
        for layer_index in range(1, len(order)):
            pos = {v: k for k, v in enumerate(order[layer_index - 1])}
            order[layer_index] = sorted(
                order[layer_index],
                key=lambda v: (
                    sum(pos[u] for u in neighbours[v] if u in pos)
                    / max(1, sum(1 for u in neighbours[v] if u in pos))
                    if any(u in pos for u in neighbours[v])
                    else len(pos),
                    v,
                ),
            )
    return order


def _place_layers(
    nodes: list[Node],
    edges: list[tuple[int, int]],
    horizontal: bool,
    gap_main: float | Callable[[list[Node], list[Node]], float],
    gap_cross: float,
) -> tuple[float, float]:
    """Place nodes in layers (left to right when horizontal, else top to bottom); return size.
    The gap between two layers is a number, or a function of the two layers' nodes."""
    order = _order(_ranks(nodes, edges), edges)
    main = 0.0
    sizes = []
    for layer in order:
        thickness = max((nodes[i].w if horizontal else nodes[i].h) for i in layer)
        length = sum((nodes[i].h if horizontal else nodes[i].w) for i in layer) + gap_cross * (
            len(layer) - 1
        )
        sizes.append((thickness, length))
    span = max(length for _, length in sizes)
    gaps = [
        gap_main([nodes[i] for i in a], [nodes[i] for i in b]) if callable(gap_main) else gap_main
        for a, b in zip(order, order[1:], strict=False)
    ]
    for k, (layer, (thickness, length)) in enumerate(zip(order, sizes, strict=True)):
        cross = (span - length) / 2
        for i in layer:
            node = nodes[i]
            if horizontal:
                _move(node, main + (thickness - node.w) / 2, cross)
                cross += node.h + gap_cross
            else:
                # top-aligned, so the branches under a decision start level; a control node
                # stays centred on the layer's first row
                lift = (thickness - node.h) / 2 if node.shape else 0.0
                _move(node, cross, main + max(lift, 0.0))
                cross += node.w + gap_cross
        main += thickness + (gaps[k] if k < len(gaps) else 0.0)
    return (main, span) if horizontal else (span, main)


def _grid(nodes: list[Node], max_width: float, cols: int | None = None) -> tuple[float, float]:
    """Unconnected nodes in a grid: the columns given, else the most that fit; the boxes of a
    column take its width."""
    best = cols or 1
    if cols is None:
        for n_cols in range(1, len(nodes) + 1):
            widths = [max(n.w for n in nodes[c::n_cols]) for c in range(n_cols)]
            fits = sum(widths) + GAP_Y * (n_cols - 1) <= max_width
            if fits and n_cols * n_cols <= 2 * len(nodes):
                best = n_cols
    widths = [max(n.w for n in nodes[c::best]) for c in range(best)]
    y = 0.0
    for start in range(0, len(nodes), best):
        row = nodes[start : start + best]
        x = 0.0
        for c, node in enumerate(row):
            _move(node, x, y)
            if not node.children:
                node.w = widths[c]
            x += widths[c] + GAP_Y
        y += max(n.h for n in row) + GAP_Y * 0.75
    return sum(widths) + GAP_Y * (best - 1), y - GAP_Y * 0.75


def _move(node: Node, x: float, y: float) -> None:
    _offset(node, x - node.x, y - node.y)


def _offset(node: Node, dx: float, dy: float) -> None:
    for n in node.walk():
        n.x += dx
        n.y += dy
        for pin in n.pins:
            pin.x += dx
            pin.y += dy


INSET = PAD + 4  # a container's children keep this far from its border
LANE = 12.0  # free lane under a container's header, for connections into nested parts
MIN_GAP = GAP_Y  # boxes side by side never come closer than this
WIDE, TALL = 0.3, 1.0  # cost of a pt of width and of height: a page column is wide, not tall


def _layout_container(node: Node, edges: list[Edge], max_width: float) -> None:
    """Lay out a container's children, then size the container around them.

    Children without connections between them form a grid. Children joined by connections
    are placed one at a time where their connections are shortest and cross nothing
    (constructive placement); each nested container among them tries a few grids (column
    count, and the corner its externally connected parts sit in) and the arrangement whose
    connections cost least is kept. Everything is deterministic."""
    _measure_header(node)
    children = node.children
    links = _links(children, edges)
    room = max_width - 2 * INSET
    if not links:
        for child in children:
            if child.children:
                _layout_container(child, edges, room * 0.6)
        width, height = _grid(children, room)
        _frame_children(node, width, height)
        return
    natural = {id(n): n.w for n in node.walk() if not n.children}
    inner = [c for c in children if c.children]
    options = [_grid_options(c, edges, room * 0.85, natural) for c in inner]
    best: tuple[float, tuple[tuple[int, list[Node]], ...]] | None = None
    for combo in itertools.islice(itertools.product(*options), 64):
        for c, (cols, order) in zip(inner, combo, strict=True):
            _apply_grid(c, edges, cols, order, natural, room)
        score, _ = _place_free(children, _links(children, edges), room)
        if best is None or score < best[0] - 1e-6:
            best = (score, combo)
    if best is not None:
        for c, (cols, order) in zip(inner, best[1], strict=True):
            _apply_grid(c, edges, cols, order, natural, room)
    _, (width, height) = _place_free(children, _links(children, edges), room)
    _frame_children(node, width, height)


def _frame_children(node: Node, width: float, height: float) -> None:
    for child in node.children:
        _offset(child, node.x + INSET, node.y + node.header + LANE)
    node.w = max(width + 2 * INSET, node.w)
    node.h = node.header + LANE + height + INSET


Link = tuple[int, int, Node, Node, float]  # child i, child j, the boxes joined, label width


def _links(children: list[Node], edges: list[Edge]) -> list[Link]:
    """Connections between children (or between parts nested in them)."""
    top = {id(n): i for i, c in enumerate(children) for n in c.walk()}
    out = []
    for e in edges:
        a, b = _box(e.source), _box(e.target)
        i, j = top.get(id(a)), top.get(id(b))
        if i is not None and j is not None and i != j:
            out.append((i, j, a, b, text_width(e.label, SMALL) if e.label else 0.0))
    return out


def _box(end: Node | Pin) -> Node:
    return end.owner if isinstance(end, Pin) else end


def _grid_options(
    c: Node, edges: list[Edge], room: float, natural: dict[int, float]
) -> list[tuple[int, list[Node]]]:
    """Column counts and orders to try for a nested container's grid: its parts connected
    to the outside go to one corner or another. A container whose parts are linked to each
    other is laid out by its links instead (one option, cols -1)."""
    kids = list(c.children)
    if _links(kids, edges):
        return [(-1, kids)]
    n = len(kids)
    inside = {id(x) for x in c.walk()}
    outward = [
        k
        for k in kids
        if any(
            (id(_box(e.source)) in {id(x) for x in k.walk()} and id(_box(e.target)) not in inside)
            or (
                id(_box(e.target)) in {id(x) for x in k.walk()} and id(_box(e.source)) not in inside
            )
            for e in edges
        )
    ]
    square = max(1, math.ceil(math.sqrt(n)))
    out: list[tuple[int, list[Node]]] = []
    for cols in sorted({max(1, square - 1), square, min(n, square + 1)}):
        widths = [max(natural.get(id(k), k.w) for k in kids[j::cols]) for j in range(cols)]
        if sum(widths) + MIN_GAP * (cols - 1) > room and cols > 1:
            continue
        rows = math.ceil(n / cols)
        rest = [k for k in kids if k not in outward]
        corners = [0, cols - 1, (rows - 1) * cols, n - 1] if outward else [0]
        for corner in corners:
            start = min(corner, n - len(outward))
            order = rest[:start] + outward + rest[start:]
            if all(order != o for _, o in out if _ == cols):
                out.append((cols, order))
    return out or [(1, kids)]


def _apply_grid(
    c: Node, edges: list[Edge], cols: int, order: list[Node], natural: dict[int, float], room: float
) -> None:
    for n in c.walk():
        if not n.children and id(n) in natural:
            n.w = natural[id(n)]
    c.children = list(order)
    if cols < 0:
        x, y = c.x, c.y
        _layout_container(c, edges, room * 0.85)
        _move(c, x, y)
        return
    for child in c.children:
        if child.children:
            _layout_container(child, edges, room * 0.6)
    _measure_header(c)
    width, height = _grid(c.children, room, cols)
    _frame_children(c, width, height)


def _place_free(children: list[Node], links: list[Link], room: float) -> tuple[float, Point]:
    """Constructive placement: the most connected child first (a container if there is
    one), then each child joined to those placed, at the candidate position where its
    connections are shortest and pass through no box. Returns the cost and the size."""
    n = len(children)
    degree = [0] * n
    for i, j, *_ in links:
        degree[i] += 1
        degree[j] += 1
    hub = max(range(n), key=lambda i: (bool(children[i].children), degree[i], -i))
    pos: dict[int, Point] = {hub: (0.0, 0.0)}
    origin = {i: (c.x, c.y) for i, c in enumerate(children)}
    while len(pos) < n:
        joined = {
            i: sum(1 for a, b, *_ in links if (a == i and b in pos) or (b == i and a in pos))
            for i in range(n)
            if i not in pos
        }
        k = max(joined, key=lambda i: (joined[i], degree[i], -i))
        best: tuple[float, Point] | None = None
        for x, y in _candidates(k, pos, children, links, origin):
            if not _fits(k, x, y, pos, children, room, links):
                continue
            cost = _cost(k, (x, y), pos, children, links, origin)
            if best is None or cost < best[0] - 1e-6:
                best = (cost, (x, y))
        if best is None:  # nothing fits beside what is placed: start a new row below
            bottom = max(pos[i][1] + children[i].h for i in pos)
            best = (0.0, (min(pos[i][0] for i in pos), bottom + MIN_GAP))
        pos[k] = best[1]
    total = sum(
        _link_cost(
            _end(a, pos[i], origin[i]),
            _end(b, pos[j], origin[j]),
            _obstacles(i, j, a, b, pos, children, origin),
        )
        for i, j, a, b, _ in links
    )
    x0 = min(pos[i][0] for i in pos)
    y0 = min(pos[i][1] for i in pos)
    x1 = max(pos[i][0] + children[i].w for i in pos)
    y1 = max(pos[i][1] + children[i].h for i in pos)
    for i, c in enumerate(children):
        _move(c, pos[i][0] - x0, pos[i][1] - y0)
    return total + WIDE * (x1 - x0) + TALL * (y1 - y0), (x1 - x0, y1 - y0)


def _end(box: Node, p: Point, origin: Point) -> Rect:
    """Where a connection can meet a box: below a container's header."""
    r = _at(box, p, origin)
    return (r[0], r[1] + box.header, r[2], r[3]) if box.children else r


def _at(box: Node, p: Point, origin: Point) -> Rect:
    """Where a box (a child, or a part nested in it) is when its child is placed at p."""
    dx, dy = p[0] - origin[0], p[1] - origin[1]
    return (box.x + dx, box.y + dy, box.x + box.w + dx, box.y + box.h + dy)


def _gap(k: int, p: int, links: list[Link], horizontal: bool) -> float:
    labels = [w for i, j, _, _, w in links if {i, j} == {k, p}]
    if not labels:
        return MIN_GAP * 1.5 if horizontal else MIN_GAP
    if horizontal:
        return max(GAP_X, max(labels) + 2 * CLEAR + 10)
    if sum(1 for w in labels if w) > 2:  # labels of a vertical bundle sit on its two outsides
        return 1e6
    return max(30.0, 2 * CLEAR + SMALL * 1.25 + 8) if any(labels) else 2 * CLEAR + 8


def _candidates(
    k: int,
    pos: dict[int, Point],
    children: list[Node],
    links: list[Link],
    origin: dict[int, Point],
) -> list[Point]:
    node = children[k]
    out: list[Point] = []
    for p in pos:  # in placement order
        px, py = pos[p]
        pw, ph = children[p].w, children[p].h
        targets = []
        for i, j, a, b, _ in links:
            if k in (i, j) and (j if i == k else i) in pos:
                mine, other, q = (a, b, j) if i == k else (b, a, i)
                r = _at(other, pos[q], origin[q])
                own = _at(mine, (0.0, 0.0), origin[k])
                targets.append(
                    (
                        (r[0] + r[2]) / 2 - (own[0] + own[2]) / 2,
                        (r[1] + r[3]) / 2 - (own[1] + own[3]) / 2,
                    )
                )
        for side in ("right", "left", "below", "above"):
            horizontal = side in ("right", "left")
            gap = _gap(k, p, links, horizontal)
            if horizontal:
                x = px + pw + gap if side == "right" else px - gap - node.w
                ys = [py, py + ph - node.h, py + (ph - node.h) / 2] + [t[1] for t in targets]
                out += [(x, y) for y in ys]
            else:
                if gap >= 1e5:  # a labelled bundle cannot run vertically: no stacking here
                    continue
                y = py + ph + gap if side == "below" else py - gap - node.h
                xs = [px, px + pw - node.w, px + (pw - node.w) / 2] + [t[0] for t in targets]
                out += [(x, y) for x in xs]
    return out


def _fits(
    k: int,
    x: float,
    y: float,
    pos: dict[int, Point],
    children: list[Node],
    room: float,
    links: list[Link],
) -> bool:
    w, h = children[k].w, children[k].h
    for p, (px, py) in pos.items():
        c = children[p]
        gx = max(px - (x + w), x - (px + c.w))
        gy = max(py - (y + h), y - (py + c.h))
        if gx >= gy and gx < _gap(k, p, links, True) - 0.01:
            return False
        if gy > gx and gy < _gap(k, p, links, False) - 0.01:
            return False
        apart_x = x >= px + c.w + MIN_GAP - 0.01 or px >= x + w + MIN_GAP - 0.01
        apart_y = y >= py + c.h + MIN_GAP - 0.01 or py >= y + h + MIN_GAP - 0.01
        if not (apart_x or apart_y):
            return False
    x0 = min([x] + [pos[p][0] for p in pos])
    x1 = max([x + w] + [pos[p][0] + children[p].w for p in pos])
    return x1 - x0 <= room + 0.01


def _cost(
    k: int,
    at: Point,
    pos: dict[int, Point],
    children: list[Node],
    links: list[Link],
    origin: dict[int, Point],
) -> float:
    trial = {**pos, k: at}
    cost = 0.0
    for i, j, a, b, _ in links:
        if k in (i, j) and i in trial and j in trial:
            cost += _link_cost(
                _end(a, trial[i], origin[i]),
                _end(b, trial[j], origin[j]),
                _obstacles(i, j, a, b, trial, children, origin),
            )

    def span(t: dict[int, Point]) -> float:
        xs = [t[i][0] for i in t] + [t[i][0] + children[i].w for i in t]
        ys = [t[i][1] for i in t] + [t[i][1] + children[i].h for i in t]
        return WIDE * (max(xs) - min(xs)) + TALL * (max(ys) - min(ys))

    return cost + span(trial) - span(pos)


def _obstacles(
    i: int,
    j: int,
    a: Node,
    b: Node,
    pos: dict[int, Point],
    children: list[Node],
    origin: dict[int, Point],
) -> list[Rect]:
    """What a connection between a (in child i) and b (in child j) must not pass through:
    the other children, the other parts inside i and j, and their containers' headers."""
    out = [_at(children[p], pos[p], origin[p]) for p in pos if p not in (i, j)]
    for top, end in ((i, a), (j, b)):
        holder = children[top]
        keep = {id(end)} | {id(x) for x in end.ancestors()}
        for n in holder.walk():
            if id(n) in keep:
                continue
            out.append(_at(n, pos[top], origin[top]))
        for n in [end, *end.ancestors()]:
            if n.children and n is not end and id(n) in {id(x) for x in holder.walk()}:
                hr = _header_box(n)
                out.append(_at_rect(hr, pos[top], origin[top]))
    return out


def _at_rect(r: Rect, p: Point, origin: Point) -> Rect:
    dx, dy = p[0] - origin[0], p[1] - origin[1]
    return (r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy)


def _header_box(n: Node) -> Rect:
    width = max([text_width(n.keyword, SMALL)] + [text_width(t, NAME, True) for t in n.lines])
    return (n.x, n.y, n.x + width + 2 * PAD, n.y + n.header)


def _link_cost(a: Rect, b: Rect, obstacles: list[Rect]) -> float:
    """Length of the best straight or one-bend path between two boxes, with a bend
    costing 30 and every box or header it passes through 400."""
    paths: list[tuple[list[tuple[Point, Point]], int]] = []
    ox0, ox1 = max(a[0], b[0]), min(a[2], b[2])
    oy0, oy1 = max(a[1], b[1]), min(a[3], b[3])
    if ox1 - ox0 >= 10 and (a[3] <= b[1] or b[3] <= a[1]):
        x = (ox0 + ox1) / 2
        y0, y1 = (a[3], b[1]) if a[3] <= b[1] else (b[3], a[1])
        paths.append(([((x, y0), (x, y1))], 0))
    if oy1 - oy0 >= 10 and (a[2] <= b[0] or b[2] <= a[0]):
        y = (oy0 + oy1) / 2
        x0, x1 = (a[2], b[0]) if a[2] <= b[0] else (b[2], a[0])
        paths.append(([((x0, y), (x1, y))], 0))
    for s, t in ((a, b), (b, a)):
        scy = (s[1] + s[3]) / 2
        tcx = (t[0] + t[2]) / 2
        corner = (tcx, scy)  # leave s sideways, reach t from above or below
        if s[0] <= tcx <= s[2] or t[1] <= scy <= t[3]:
            continue
        start = (s[2] if tcx > s[2] else s[0], scy)
        end = (tcx, t[1] if scy < t[1] else t[3])
        paths.append(([(start, corner), (corner, end)], 1))
    if not paths:
        return abs((a[0] + a[2]) - (b[0] + b[2])) / 2 + abs((a[1] + a[3]) - (b[1] + b[3])) / 2 + 400
    best = math.inf
    for segments, bends in paths:
        length = sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in segments)
        hits = sum(
            1
            for r in obstacles
            if any(
                min(p[0], q[0]) < r[2] + 2
                and max(p[0], q[0]) > r[0] - 2
                and min(p[1], q[1]) < r[3] + 2
                and max(p[1], q[1]) > r[1] - 2
                for p, q in segments
            )
        )
        best = min(best, length + 30 * bends + 400 * hits)
    return best


def _measure_header(node: Node) -> None:
    widths = [text_width(node.keyword, SMALL)] + [text_width(t, NAME, True) for t in node.lines]
    widths += [text_width(p, PIN_TEXT) + 10 for p in node.style.pills]
    node.header = PAD + SMALL * 1.25 + NAME * 1.25 * len(node.lines) + 2
    node.w = (
        max(widths)
        + 2 * PAD
        + (sum(text_width(p, PIN_TEXT) + 12 for p in node.style.pills) if node.frame else 0)
    )


SHAPES = {  # control nodes: width, height (fork and join turn across a top-down layout)
    "start": (10.0, 10.0),
    "done": (12.0, 12.0),
    "decision": (18.0, 18.0),
    "merge": (18.0, 18.0),
    "fork": (5.0, 30.0),
    "join": (5.0, 30.0),
}
ROOM = 503.5  # the double-column preset less the margins


def _layout_action(
    frame: Node,
    edges: list[Edge],
    keep_order: bool = False,
    max_width: float = ROOM,
    nested: bool = False,
) -> None:
    """Actions and control nodes in layers by data dependency and succession, left to right
    (top to bottom when that is too wide); an action with a nested body is laid out first, then
    placed as one box. Then each side's pins are ordered by where their other ends are, later
    actions moved so their incoming flows run straight, and the frame's parameters placed level
    with what they bind to."""
    # sides as for left to right; a top-down layout below moves them again (a re-layout must
    # not inherit the sides of an earlier attempt)
    if not nested:
        for p in frame.pins:
            p.side = p.fixed_side or ("left" if p.direction == "in" else "right")
    for c in frame.children:
        if not c.shape:
            for p in c.pins:
                p.side = "left" if p.direction == "in" else "right"
    for c in frame.children:
        if c.children:
            _layout_action(c, edges, keep_order, max_width * 0.92, nested=True)
    children = frame.children
    index = {id(c): i for i, c in enumerate(children)}

    def lift(end: Node | Pin) -> Node | None:
        node: Node | None = _box(end)
        while node is not None and id(node) not in index:
            node = node.parent
        return node

    pairs = []
    here = []  # the edges between this level's boxes
    for e in edges:
        a, b = lift(e.source), lift(e.target)
        if a is not None and b is not None and a is not b:
            pairs.append((index[id(a)], index[id(b)]))
            here.append(e)
    labels = max([text_width(e.label, SMALL) for e in here if e.label] or [0])
    gap = max(GAP_X, labels + 2 * CLEAR + 16)
    if nested:
        _measure(frame)  # header with the action's own compartments
    else:
        _measure_header(frame)
    side_labels = {
        side: [text_width(p.label, SMALL) for p in frame.pins if p.side == side]
        for side in ("left", "right")
    }
    left = max(side_labels["left"] or [0]) + 24 if side_labels["left"] else 12
    right = max(side_labels["right"] or [0]) + 24 if side_labels["right"] else 12
    top = frame.header + (8 if nested else 10)
    width, height = _place_layers(
        children, pairs, horizontal=True, gap_main=gap, gap_cross=GAP_Y * 2
    )
    snaked = False
    if width > max_width - left - right and len(children) >= 4:
        snake = _snake(children, pairs, max_width - left - right, gap)
        if snake is not None:
            width, height = snake
            snaked = True
    downward = width > max_width - left - right and len(children) > 1 and not snaked
    if downward and not nested:  # inputs on the top border, outputs on the bottom, or a side
        for p in frame.pins:
            p.side = p.fixed_side or ("top" if p.direction == "in" else "bottom")
        left = right = 12.0
        for side in ("left", "right"):
            widths = [text_width(p.label, SMALL) for p in frame.pins if p.side == side]
            if widths:
                margin = max(widths) + 24
                left, right = (margin, right) if side == "left" else (left, margin)
    if downward:  # top to bottom: bars lie across, pins move to the top and bottom sides
        for c in children:
            if c.shape in ("fork", "join"):
                c.w, c.h = SHAPES[c.shape][1], SHAPES[c.shape][0]
            if c.pins and not c.shape:
                for p in c.pins:
                    p.side = "top" if p.direction == "in" else "bottom"
                if c.children:
                    _layout_action(c, edges, keep_order, c.w, nested=True)
                else:
                    _measure(c)

        def vertical_gap(above: list[Node], below: list[Node]) -> float:
            """Room for the line stubs and arrowhead, and for pin labels that sit there."""
            label = SMALL * 1.25 + 2
            out = any(p.side == "bottom" for n in above for p in n.pins)
            into = any(p.side == "top" for n in below for p in n.pins)
            # room for guards below a decision: two lines when its branches go both ways
            guards = max([_branches(n, edges) for n in above if n.shape == "decision"] or [0])
            ups = {id(n) for top in above for n in top.walk()}
            downs = {id(n) for low in below for n in low.walk()}
            labelled = any(
                e.label
                and not (isinstance(e.source, Node) and e.source.shape)
                and id(_box(e.source)) in ups
                and id(_box(e.target)) in downs
                for e in edges
            )  # an edge label between the rows needs a row of its own, clear of the bindings
            extra = (label + 2 * CLEAR) if labelled and out and into else 0.0
            return 2 * CLEAR + 8 + label * (out + into + min(guards, 2)) + extra

        def place_down() -> tuple[float, float]:
            return _place_layers(
                children,
                pairs,
                horizontal=False,
                gap_main=vertical_gap,
                gap_cross=max(GAP_X, labels + 2 * CLEAR + 8),
            )

        width, height = place_down()
        # still too wide: the widest nested bodies are laid out narrower, one at a time
        for c in sorted(children, key=lambda n: -n.w):
            if width <= max_width - left - right:
                break
            if c.children and len(c.children) > 1:
                x, y = c.x, c.y
                _layout_action(c, edges, keep_order, c.w * 0.6, nested=True)
                _move(c, x, y)
                width, height = place_down()
    if downward and any(p.side == "top" for c in children for p in c.pins):
        top += 2 * CLEAR + SMALL * 1.25 + 4  # the labels and stubs of pins on the top row
    for c in children:
        _offset(c, frame.x + left, frame.y + top)
    frame.w = max(frame.w, left + width + right)
    for c in children:
        _place_pins(c)
    for _ in range(3):
        if not nested:
            _frame_pins(frame, edges, frame.y + top)
        if keep_order:
            break
        for c in children:
            _order_pins(c, edges)
            _place_pins(c)
    if not downward and not snaked:
        _straighten(frame, edges, frame.y + top)
    else:
        _straighten_down(frame, edges, max(GAP_X, labels + 2 * CLEAR + 8))
    bottom = max([c.y + c.h for c in children] or [frame.y + top])
    frame.h = bottom - frame.y + (10 if nested else 14)
    if nested:
        _place_pins(frame)
        sideways = [p for p in frame.pins if p.side in ("left", "right")]
        frame.h = max(frame.h, frame.header + PIN_STEP * len(sideways) + 6)
    elif downward:
        if any(p.side == "bottom" for p in frame.pins):
            frame.h += SMALL * 1.25 + 8  # room for the labels of the outputs, inside
        _frame_pins_across(frame, edges)
        if any(p.side in ("left", "right") for p in frame.pins):
            _frame_pins(frame, edges, frame.y + top)
    else:
        _frame_pins(frame, edges, frame.y + top)
        frame.h = max(frame.h, max([p.y - frame.y + 14 for p in frame.pins] or [0]))
        if _narrow(frame):
            _frame_pins(frame, edges, frame.y + top)


def _frame_pins_across(frame: Node, edges: list[Edge]) -> None:
    """A top-down frame's inputs on its top border, outputs on its bottom border, each above
    or below the nearest pin it binds to; top pins keep clear of the frame's name."""
    name = max(
        [text_width(frame.keyword, SMALL)] + [text_width(t, NAME, True) for t in frame.lines]
    )
    for side in ("top", "bottom"):
        group = [p for p in frame.pins if p.side == side]
        y = frame.y if side == "top" else frame.y + frame.h
        lo = frame.x + (2 * PAD + name + 10 if side == "top" else 12)
        wanted = []
        for k, p in enumerate(group):
            ends = sorted((abs(q.y - y), q.x) for q in _others(p, edges))
            wanted.append((ends[0][1] if ends else lo, k, p))
        x_prev = lo - 1e9
        last = None
        for want, _, p in sorted(wanted):
            x = max(want, lo, x_prev)
            p.x, p.y = x, y
            x_prev = x + text_width(p.label, SMALL) + PIN + 12
            last = p
        if last is not None:  # keep the last label inside the frame
            over = last.x + text_width(last.label, SMALL) + PIN + 8 - (frame.x + frame.w)
            if over > 0:
                frame.w += over


def _narrow(frame: Node) -> bool:
    """Give back the margins kept for the frame's parameter labels where no label is beside a
    box: move the boxes left and the right border in, as far as the labels beside them allow."""
    from prettyview.routing import _pin_label_rect

    boxes = frame.children
    if not boxes:
        return False

    def beside(label: tuple[float, float, float, float], n: Node) -> bool:
        return label[3] > n.y - 6 and label[1] < n.y + n.h + 6

    left_pins = [p for p in frame.pins if p.side == "left"]
    right_pins = [p for p in frame.pins if p.side == "right"]
    shift = min(
        n.x
        - max(
            [frame.x + 12.0] + [r[2] + 10 for r in map(_pin_label_rect, left_pins) if beside(r, n)]
        )
        for n in boxes
    )
    if shift > 0.5:
        for n in boxes:
            _offset(n, -shift, 0.0)
    end = frame.x + frame.w
    trim = min(
        end
        - (n.x + n.w)
        - max([12.0] + [end - r[0] + 10 for r in map(_pin_label_rect, right_pins) if beside(r, n)])
        for n in boxes
    )
    frame.w -= max(trim, 0.0)  # measured after the shift, which it already includes
    head = text_width(frame.keyword, SMALL), *[text_width(t, NAME, True) for t in frame.lines]
    frame.w = max(frame.w, max(head) + 2 * PAD)
    return shift > 0.5 or trim > 0.5


def _others(pin: Pin, edges: list[Edge]) -> list[Pin]:
    out = []
    for e in edges:
        if e.source is pin and isinstance(e.target, Pin):
            out.append(e.target)
        elif e.target is pin and isinstance(e.source, Pin):
            out.append(e.source)
    return out


def _order_pins(node: Node, edges: list[Edge]) -> None:
    """Each side's pins in the order of where what they connect to lies along that side."""
    for side in ("left", "right", "top", "bottom"):
        group = [p for p in node.pins if p.side == side]
        keys = []
        along = side in ("top", "bottom")
        for k, p in enumerate(group):
            at = [q.x if along else q.y for q in _others(p, edges)]
            keys.append((sum(at) / len(at) if at else (p.x if along else p.y), k))
        ordered = [group[k] for _, k in sorted(keys)]
        if along and group:  # gather the pins at the end of the side facing their other ends
            node.pins_right.discard(side)
            if sum(v for v, _ in keys) / len(keys) > node.x + node.w / 2:
                node.pins_right.add(side)
        rest = [p for p in node.pins if p.side != side]
        node.pins = (ordered + rest) if side == "left" else (rest + ordered)


def _frame_pins(frame: Node, edges: list[Edge], top: float) -> None:
    """A parameter of the frame goes level with the nearest pin it binds to that a straight
    line reaches; when no line is straight, just above or below the action in the way."""
    boxes = frame.children
    for side, x in (("left", frame.x), ("right", frame.x + frame.w)):
        side_pins = [p for p in frame.pins if p.side == side]
        wanted = []
        for p in side_pins:
            # a pin on a top or bottom side is met from above or below: level just outside it
            ends = sorted(
                (
                    abs(q.x - x),
                    q.y - 14 if q.side == "top" else q.y + 14 if q.side == "bottom" else q.y,
                    q.x,
                )
                for q in _others(p, edges)
            )
            if not ends:
                wanted.append(top)
                continue

            def blocked(y: float, qx: float, x: float = x, side: str = side) -> bool:
                lo, hi = (x, qx) if side == "left" else (qx, x)
                return any(
                    b.x < hi - 0.01
                    and b.x + b.w > lo + 0.01
                    and b.y - CLEAR < y < b.y + b.h + CLEAR
                    for b in boxes
                )

            # the nearest end a straight line reaches; the other ends branch off that line
            _, y, qx = next((e for e in ends if not blocked(e[1], e[2])), ends[0])
            lo, hi = (x, qx) if side == "left" else (qx, x)
            for _ in range(len(boxes) + 1):
                across = [
                    b
                    for b in boxes
                    if b.x < hi - 0.01
                    and b.x + b.w > lo + 0.01
                    and b.y - CLEAR < y < b.y + b.h + CLEAR
                ]
                if not across:
                    break
                b = across[0]
                up, down = b.y - CLEAR - 2, b.y + b.h + CLEAR + 2
                y = up if abs(up - y) < abs(down - y) and up > top else down
            wanted.append(y)
        placed = sorted(zip(wanted, range(len(side_pins)), side_pins, strict=True))
        y_prev = top - PIN_STEP
        for want, _, p in placed:
            p.x, p.y = x, max(want, y_prev + PIN_STEP)
            y_prev = p.y


def _straighten(frame: Node, edges: list[Edge], top: float) -> None:
    """Move an action (or else the action the flow comes from) vertically so the first flow
    into it from an earlier action is a straight line, when that overlaps nothing."""
    for node in sorted(frame.children, key=lambda n: (n.x, n.y)):
        for e in edges:
            if e.kind != "flow" or not isinstance(e.target, Pin) or e.target.owner is not node:
                continue
            if not isinstance(e.source, Pin) or e.source.owner.x >= node.x:
                continue
            if e.source.owner.parent is not frame or node.parent is not frame:
                continue
            dy = e.source.y - e.target.y
            # move the target to the source's height, or else the source to the target's
            for mover, shift in ((node, dy), (e.source.owner, -dy)):
                y = mover.y + shift
                clash = any(
                    o is not mover
                    and o.x < mover.x + mover.w + GAP_Y
                    and mover.x < o.x + o.w + GAP_Y
                    and o.y < y + mover.h + GAP_Y
                    and y < o.y + o.h + GAP_Y
                    for o in frame.children
                )
                if not clash and y >= top:
                    _offset(mover, 0.0, shift)
                    _place_pins(mover)
                    break
            break


def _snake(
    nodes: list[Node], pairs: list[tuple[int, int]], room: float, gap: float
) -> tuple[float, float] | None:
    """A chain (one box per layer, no pins) too long for one row: rows of as many as fit, every
    other row running right to left, so that each row turns down at its end."""
    order = _order(_ranks(nodes, pairs), pairs)
    if any(len(layer) != 1 for layer in order) or any(n.pins for n in nodes):
        return None
    chain = [nodes[layer[0]] for layer in order]
    for per_row in range(len(chain) - 1, 1, -1):
        rows = [chain[i : i + per_row] for i in range(0, len(chain), per_row)]
        columns = [
            max(
                row[j if r % 2 == 0 else len(row) - 1 - j].w if j < len(row) else 0.0
                for r, row in enumerate(rows)
            )
            for j in range(per_row)
        ]
        if sum(columns) + gap * (per_row - 1) <= room:
            break
    else:
        return None
    xs = [sum(columns[:j]) + gap * j for j in range(per_row)]
    y = 0.0
    for r, row in enumerate(rows):
        for j, node in enumerate(row):
            col = j if r % 2 == 0 else per_row - 1 - j
            _move(node, xs[col] + (columns[col] - node.w) / 2, y)
        y += max(n.h for n in row) + 2 * CLEAR + 18
    return sum(columns) + gap * (per_row - 1), y - (2 * CLEAR + 18)


def _straighten_down(frame: Node, edges: list[Edge], gap: float = GAP_Y) -> None:
    """In a top-down layout: move an action sideways so the first flow into it from an action
    above runs straight down, when that overlaps nothing and stays in the frame."""
    for node in sorted(frame.children, key=lambda n: (n.y, n.x)):
        for e in edges:
            if e.kind != "flow" or not isinstance(e.target, Pin) or e.target.owner is not node:
                continue
            if not isinstance(e.source, Pin) or e.source.owner.parent is not frame:
                continue
            if node.parent is not frame or e.source.owner.y >= node.y:
                continue
            x = node.x + e.source.x - e.target.x
            clash = any(
                o is not node
                and o.x < x + node.w + gap
                and x < o.x + o.w + gap
                and o.y < node.y + node.h + GAP_Y
                and node.y < o.y + o.h + GAP_Y
                for o in frame.children
            )
            right = max(o.x + o.w for o in frame.children)  # never wider than it is
            if not clash and x >= frame.x + 12 and x + node.w <= right:
                _offset(node, x - node.x, 0.0)
            break


def _place_pins(node: Node) -> None:
    for side in ("top", "bottom"):
        group = [p for p in node.pins if p.side == side]
        if side in node.pins_right:  # gathered at the right end, labels to their left
            x = node.x + node.w - 8 - PIN / 2
            for p in reversed(group):
                p.x, p.y = x, node.y if side == "top" else node.y + node.h
                x -= text_width(p.label, SMALL) + PIN + 12
            continue
        x = node.x + 8 + PIN / 2
        for p in group:
            p.x, p.y = x, node.y if side == "top" else node.y + node.h
            x += text_width(p.label, SMALL) + PIN + 12
    for side in ("left", "right"):
        group = [p for p in node.pins if p.side == side]
        for k, p in enumerate(group):
            p.x = node.x if side == "left" else node.x + node.w
            p.y = node.y + node.header + PIN_STEP * (k + 1) - 2


def _branches(node: Node, edges: list[Edge]) -> int:
    """How many guarded lines leave a decision."""
    return sum(1 for e in edges if e.source is node and e.label)


def _top_child(node: Node, index: dict[int, int]) -> int | None:
    """The index of the child of the laid-out level that holds node."""
    current: Node | None = node
    while current is not None and id(current) not in index:
        current = current.parent
    return index.get(id(current)) if current is not None else None
