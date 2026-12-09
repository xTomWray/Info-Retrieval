"""Sizes of boxes and their automatic, deterministic placement."""

from __future__ import annotations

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
    text_width,
)
from prettyview.diagram import Edge, Node, Pin, Row


def _measure(node: Node) -> None:
    """Size of a node without children: keyword, name lines, compartments, pins."""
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
    if node.pins:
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
    gap_main: float,
    gap_cross: float,
) -> tuple[float, float]:
    """Place nodes in layers (left to right when horizontal, else top to bottom); return size."""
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
    for layer, (thickness, length) in zip(order, sizes, strict=True):
        cross = (span - length) / 2
        for i in layer:
            node = nodes[i]
            if horizontal:
                _move(node, main + (thickness - node.w) / 2, cross)
                cross += node.h + gap_cross
            else:
                _move(node, cross, main)
                cross += node.w + gap_cross
        main += thickness + gap_main
    main -= gap_main
    return (main, span) if horizontal else (span, main)


def _grid(nodes: list[Node], max_width: float) -> tuple[float, float]:
    """Unconnected nodes in a grid: the most columns that fit, rows of equal height."""
    best = 1
    for cols in range(1, len(nodes) + 1):
        widths = [max(n.w for n in nodes[c::cols]) for c in range(cols)]
        if sum(widths) + GAP_Y * (cols - 1) <= max_width and cols * cols <= 2 * len(nodes):
            best = cols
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


def _layout_container(node: Node, edges: list[Edge], max_width: float) -> None:
    """Lay out a container's children (recursively), then size the container around them."""
    for child in node.children:
        if child.children:
            _layout_container(child, edges, max_width * 0.6)
    children = node.children
    index = {id(c): i for i, c in enumerate(children)}

    def lift(n: Node | Pin) -> int | None:
        current: Node | None = n.owner if isinstance(n, Pin) else n
        while current is not None and id(current) not in index:
            current = current.parent
        return index.get(id(current)) if current is not None else None

    pairs = []
    for e in edges:
        a, b = lift(e.source), lift(e.target)
        if a is not None and b is not None and a != b:
            pairs.append((a, b))
    _measure_header(node)
    if pairs:
        labels = max([text_width(e.label, SMALL) for e in edges if e.label] or [0])
        width, height = _place_layers(
            children, pairs, horizontal=True, gap_main=max(GAP_X, labels + 14), gap_cross=GAP_Y
        )
        if width + 2 * (PAD + 4) > max_width:  # too wide across: lay the layers out downwards
            width, height = _place_layers(
                children,
                pairs,
                horizontal=False,
                gap_main=max(GAP_X, 2 * SMALL * 1.25 + 12),
                gap_cross=max(GAP_Y, labels / 2 + 10),
            )
    else:
        width, height = _grid(children, max_width)
    inset = PAD + 4
    lane = 12.0  # a free lane under the header for connections into nested parts
    for child in children:
        _offset(child, node.x + inset, node.y + node.header + lane)
    node.w = max(width + 2 * inset, node.w)
    node.h = node.header + lane + height + inset


def _measure_header(node: Node) -> None:
    widths = [text_width(node.keyword, SMALL)] + [text_width(t, NAME, True) for t in node.lines]
    widths += [text_width(p, PIN_TEXT) + 10 for p in node.style.pills]
    node.header = PAD + SMALL * 1.25 + NAME * 1.25 * len(node.lines) + 2
    node.w = (
        max(widths)
        + 2 * PAD
        + (sum(text_width(p, PIN_TEXT) + 12 for p in node.style.pills) if node.frame else 0)
    )


def _layout_action(frame: Node, edges: list[Edge]) -> None:
    children = frame.children
    index = {id(c): i for i, c in enumerate(children)}
    pairs = []
    for e in edges:
        a = e.source.owner if isinstance(e.source, Pin) else e.source
        b = e.target.owner if isinstance(e.target, Pin) else e.target
        if id(a) in index and id(b) in index and a is not b:
            pairs.append((index[id(a)], index[id(b)]))
    labels = max([text_width(e.label, SMALL) for e in edges if e.kind == "flow"] or [0])
    pin_labels = max([text_width(p.label, SMALL) for c in children for p in c.pins] or [0])
    gap = max(GAP_X, labels + 20)
    width, height = _place_layers(
        children, pairs, horizontal=True, gap_main=gap, gap_cross=GAP_Y * 2
    )
    _measure_header(frame)
    left = max([text_width(p.label, SMALL) for p in frame.pins if p.side == "left"] or [0]) + 24
    right = max([text_width(p.label, SMALL) for p in frame.pins if p.side == "right"] or [0]) + 24
    del pin_labels
    top = frame.header + 10
    for c in children:
        _offset(c, left, top)
    frame.w = max(frame.w, left + width + right)
    frame.h = top + height + 14
    for c in children:
        _place_pins(c)
    # frame pins: in on the left border, out on the right, near what they bind to
    for side, x in (("left", frame.x), ("right", frame.x + frame.w)):
        side_pins = [p for p in frame.pins if p.side == side]
        wanted = []
        for p in side_pins:
            ys = [
                q.y
                for e in edges
                for q in (e.source, e.target)
                if isinstance(q, Pin) and (e.source is p or e.target is p) and q is not p
            ]
            wanted.append(sum(ys) / len(ys) if ys else top)
        placed = sorted(zip(wanted, range(len(side_pins)), side_pins, strict=True))
        y_prev = top - 4.0
        for want, _, p in placed:
            p.x, p.y = x, max(want, y_prev + PIN_STEP)
            y_prev = p.y
        frame.h = max(frame.h, y_prev + 14)


def _place_pins(node: Node) -> None:
    for side in ("left", "right"):
        group = [p for p in node.pins if p.side == side]
        for k, p in enumerate(group):
            p.x = node.x if side == "left" else node.x + node.w
            p.y = node.y + node.header + PIN_STEP * (k + 1) - 2
