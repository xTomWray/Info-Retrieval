"""Building the diagram of a view: general, interconnection and action flow."""

from __future__ import annotations

import itertools
import math
from typing import Any

from prettyview.check import crossings
from prettyview.common import (
    GAP_X,
    GAP_Y,
    MARGIN,
    NAME,
    PAPER,
    PRESETS,
    SMALL,
    Element,
    PrettyViewError,
    text_width,
)
from prettyview.diagram import Diagram, Edge, Node, Pin, Row, _all_nodes
from prettyview.layout import (
    _layout_action,
    _layout_container,
    _measure,
    _move,
    _offset,
    _order,
    _place_layers,
    _ranks,
)
from prettyview.model import COMPARTMENTS, Model
from prettyview.routing import place_labels, route
from prettyview.style import Style, style_of


def _label(model: Model, e: Element, config: dict[str, Any], with_type: bool = True) -> str:
    short = model.short(e) if config.get("short_names") else ""
    text = (f"<'{short}'> " if short else "") + model.name(e)
    kind = model.type_label(e) if with_type and not model.is_definition(e) else ""
    return text + (f" : {kind}" if kind else "") + (model.multiplicity(e) if with_type else "")


def _row_text(model: Model, e: Element, config: dict[str, Any]) -> str:
    """A compartment line: ``name : Type`` and, for an attribute with a value, ``= value``."""
    text = _label(model, e, config, with_type=bool(config.get("attribute_types", True)))
    if e["@type"] == "AttributeUsage":
        value = model.value_text(
            e, int(config.get("max_value_chars", 0)), bool(config.get("short_hashes", False))
        )
        if value is not None:
            text += f" = {value}"
    return text


def _compartments(
    groups: dict[str, list[Row]], kind: str, config: dict[str, Any]
) -> list[tuple[str, list[Row]]]:
    """The compartments the config shows in this kind of view, each cut to its line cap."""
    shown = config.get("compartments", {}).get(kind)
    if shown is None:
        shown = list(groups) if kind == "general" else ["attributes"]
    lines = config.get("compartment_lines", 0)  # one cap, or a cap per kind of view
    cap = int(lines.get(kind, 0) if isinstance(lines, dict) else lines)
    limit = float(config.get("max_row_width", 150))
    out = []
    for title in shown:
        rows = [line for row in groups.get(title, []) for line in _wrap(row, limit)]
        if not rows:
            continue
        if cap and len(rows) > cap:
            more = len(rows) - cap + 1
            rows = rows[: cap - 1] + [Row(f"\u2026({more} more)", rows[cap - 1].element, Style())]
        out.append((title, rows))
    return out


def _wrap(row: Row, limit: float) -> list[Row]:
    """A long row broken after its commas; continuation lines are indented."""
    if text_width(row.text, SMALL) <= limit or ", " not in row.text:
        return [row]
    lines: list[str] = []
    for piece in row.text.split(", "):
        if lines and text_width(lines[-1] + ", " + piece, SMALL) <= limit:
            lines[-1] += ", " + piece
        else:
            lines.append(("    " if lines else "") + piece)
    out = [Row(lines[0] + ",", row.element, row.style)]
    out += [
        Row(t + ("," if k < len(lines) - 2 else ""), row.element, Style())
        for k, t in enumerate(lines[1:])
    ]
    return out


def _own_rows(model: Model, e: Element, config: dict[str, Any]) -> dict[str, list[Row]]:
    """Rows of the attributes an element owns (or redefines), for the usage boxes."""
    rows = [
        Row(_row_text(model, m, config), m, style_of(model, m, config))
        for m in model.members(e)
        if m["@type"] == "AttributeUsage"
    ]
    return {"attributes": rows} if rows else {}


def _name_lines(text: str, max_width: float) -> list[str]:
    """Break a long name line before its ' : Type'; never inside a name."""
    if text_width(text, NAME, True) <= max_width or " : " not in text:
        return [text]
    head, tail = text.split(" : ", 1)
    return [head, ": " + tail]


def _node(model: Model, e: Element, config: dict[str, Any]) -> Node:
    style = style_of(model, e, config)
    keyword = " ".join(f"«{k}»" for k in [*style.keywords, model.keyword(e)])
    lines = _name_lines(_label(model, e, config), float(config.get("max_name_width", 96)))
    return Node(e, keyword, lines, model.is_definition(e), style)


TITLES = {
    "general": "general view",
    "interconnection": "interconnection view",
    "action": "action flow view",
}


def build(model: Model, view: Element, config: dict[str, Any]) -> Diagram:
    own = config.get("views", {}).get(model.name(view), {})  # settings for this view only
    config = {**config, **own}
    if (config.get("preset") or "double") in PAPER:  # presentation options for paper only
        config = {**config, **config.get("paper", {}).get(model.name(view), {})}
    kind = model.view_kind(view)
    exposed = model.exposed(view)
    title = f"{TITLES[kind]}  {model.name(view)}"
    if kind == "general":
        diagram = _general(model, view, exposed, config)
    elif kind == "interconnection":
        diagram = _interconnection(model, view, exposed, config)
    else:
        diagram = _action(model, view, exposed, config)
    diagram.title = title
    # ELK for action flow views, PrettyView's own for the others, unless the config says
    backend = config.get("layout") or ("elk" if kind == "action" else "builtin")
    if backend == "elk":  # placement and routing by ELK (layout_elk.py)
        from prettyview import layout_elk

        preset = config.get("preset") or "double"
        room = float(config.get("max_width", PRESETS[preset]))
        layout_elk.layout(diagram, room - 2 * MARGIN, paper=preset in PAPER)
        diagram.engine = layout_elk.engine()
    elif backend == "builtin":
        if kind == "action":
            _order_by_routes(diagram)
        route(diagram)
        place_labels(diagram)
    else:
        raise PrettyViewError(f"layout {backend!r}: use builtin or elk")
    diagram.legend = sorted(
        {i for n in _all_nodes(diagram) for i in n.style.legend}
        | {
            i
            for n in _all_nodes(diagram)
            for c in n.compartments
            for r in c[1]
            for i in r.style.legend
            if _drawn_on_rows(config, i)
        }
    )
    return diagram


def _general(
    model: Model, view: Element, exposed: list[Element], config: dict[str, Any]
) -> Diagram:
    """Definitions as boxes with compartments of the exposed usages they own; a part a
    definition owns is also drawn as a composition to its definition when that is shown."""
    ids = {e["@id"] for e in exposed}
    shown = [
        e for e in exposed if model.is_definition(e) or e.get("owner", {}).get("@id") not in ids
    ]
    nodes = [_node(model, e, config) for e in shown]
    by_id = {n.element["@id"]: n for n in nodes}
    edges: list[Edge] = []
    pairs: list[tuple[int, int]] = []
    for index, node in enumerate(nodes):
        groups: dict[str, list[Row]] = {}
        for m in model.members(node.element):
            if m["@id"] in ids and m["@type"] in COMPARTMENTS and node.definition:
                groups.setdefault(COMPARTMENTS[m["@type"]], []).append(
                    Row(_row_text(model, m, config), m, style_of(model, m, config))
                )
                for t in model.types(m):
                    target = by_id.get(t.get("@id"))
                    if target is not None and target is not node:
                        edges.append(Edge("composition", node, target, model.name(m), m))
                        pairs.append((index, nodes.index(target)))
        node.compartments = _compartments(groups, "general", config)
        for r in model.relationships(node.element):  # specialization: a def's general defs
            if r["@type"] == "Subclassification":
                general = by_id.get((r.get("superclassifier") or {}).get("@id", ""))
                if general is not None and general is not node:
                    edges.append(Edge("specialization", node, general, "", r))
                    pairs.append((index, nodes.index(general)))
        if not node.definition:
            for t in model.types(node.element):
                target = by_id.get(t.get("@id"))
                if target is not None:
                    edges.append(Edge("typing", node, target, "", None))
                    pairs.append((index, nodes.index(target)))
        _measure(node)
    width, height = _place_layers(
        nodes, pairs, horizontal=False, gap_main=GAP_X, gap_cross=GAP_Y * 1.5
    )
    room = float(config.get("max_width", PRESETS[config.get("preset") or "double"])) - 2 * MARGIN
    if width > room:  # a layer too wide for the page is wrapped into rows
        width, height = _wrap_layers(nodes, pairs, room, GAP_X, GAP_Y * 1.5)
    return Diagram(view, "general", "", nodes, edges, width=width, height=height)


def _end_path(model: Model, end: Element) -> list[Element]:
    """The features a connector end reaches: one usage, or a chain such as ir.sources."""
    for r in model.relationships(end):
        if r["@type"] == "ReferenceSubsetting":
            target = model.get(r.get("referencedFeature"))
            if target is None:
                return []
            chain = [model.get(c) for c in target.get("chainingFeature", [])]
            return [c for c in chain if c is not None] if chain else [target]
    return []


def _interconnection(
    model: Model, view: Element, exposed: list[Element], config: dict[str, Any]
) -> Diagram:
    """One part def as a frame around its parts; or, when the view exposes part usages and no
    part def, each of those usages as a root of its own, placed as one diagram."""
    ids = {e["@id"] for e in exposed}
    roots = [e for e in exposed if e["@type"] == "PartDefinition"]
    roots = [
        r
        for r in roots
        if not any(
            model.get(t) is r for e in roots for m in model.members(e) for t in model.types(m)
        )
    ] or roots[:1]
    if roots:
        omitted_here: list[str] = []
        frame, edges = _frame_of_parts(model, roots[0], config, omitted_here)
        drawn = Diagram(view, "interconnection", "", [frame], edges, width=frame.w, height=frame.h)
        drawn.omitted = omitted_here
        return drawn
    usages = [
        e for e in exposed if e["@type"] == "PartUsage" and e.get("owner", {}).get("@id") not in ids
    ]
    if not usages:
        raise PrettyViewError(
            f"view {model.name(view)}: an interconnection view must expose a part def or parts"
        )
    holder = Node(view, "", [], False, Style())
    owners = []
    for u in usages:
        owner = model.get(u.get("owner"))
        if owner is not None and owner not in owners:
            owners.append(owner)
    omitted: list[str] = []
    edges = _grow_parts(model, holder, usages, owners, config, omitted)
    _layout_container(
        holder,
        edges,
        float(config.get("max_width", PRESETS[config.get("preset") or "double"])) - 2 * MARGIN,
    )
    tops = list(holder.children)
    x0 = min(n.x for n in tops)
    y0 = min(n.y for n in tops)
    for n in tops:
        n.parent = None
        _offset(n, -x0, -y0)
    width = max(n.x + n.w for n in tops)
    height = max(n.y + n.h for n in tops)
    diagram = Diagram(view, "interconnection", "", tops, edges, width=width, height=height)
    diagram.omitted = omitted
    return diagram


def _parts(model: Model, e: Element, items: bool = False) -> list[Element]:
    kinds = ("PartUsage", "PortUsage", "ItemUsage") if items else ("PartUsage", "PortUsage")
    return [m for m in model.members(e) if m["@type"] in kinds]


def _frame_of_parts(
    model: Model, root: Element, config: dict[str, Any], omitted: list[str] | None = None
) -> tuple[Node, list[Edge]]:
    frame = _node(model, root, config)
    frame.frame = True
    parts = _parts(model, root, bool(config.get("show_items")))
    edges = _grow_parts(model, frame, parts, [root], config, omitted)
    _layout_container(
        frame,
        edges,
        float(config.get("max_width", PRESETS[config.get("preset") or "double"])) - 2 * MARGIN,
    )
    return frame, edges


def _grow_parts(
    model: Model,
    holder: Node,
    tops: list[Element],
    owners: list[Element],
    config: dict[str, Any],
    omitted: list[str] | None = None,
) -> list[Edge]:
    """The parts (and, with show_items, the items) below each of tops, nested as their
    definitions nest them; and the connections the owners declare between drawn parts."""
    items = bool(config.get("show_items"))
    usage_nodes: dict[tuple[str, ...], Node] = {}

    def grow(parent: Node, members: list[Element], path: tuple[str, ...], depth: int) -> None:
        for m in members:
            node = _node(model, m, config)
            node.compartments = _compartments(
                _own_rows(model, m, config), "interconnection", config
            )
            node.parent = parent
            parent.children.append(node)
            key = (*path, m["@id"])
            usage_nodes[key] = node
            if m["@type"] != "ItemUsage":  # an item is drawn as a leaf
                typed = [model.get(t) for t in model.types(m)]
                inner = [t for t in typed if t is not None and _parts(model, t, items)]
                below = _parts(model, inner[0] if inner else m, items)
                if depth < 4 and below:
                    grow(node, below, key, depth + 1)
            if not node.children:
                _measure(node)

    grow(holder, tops, (), 0)
    edges: list[Edge] = []
    scopes = list(owners)
    definitions: list[Element] = []
    for node in usage_nodes.values():  # connections a drawn part (or its definition) declares
        scopes.append(node.element)
        definitions += [t for t in (model.get(x) for x in model.types(node.element)) if t]
    scopes += definitions
    drawn = {n.element["@id"] for n in usage_nodes.values()}
    if holder.frame:  # the owner is drawn as the frame (not in a view of several roots)
        drawn |= {o["@id"] for o in owners}
    seen: set[str] = set()
    for owner in scopes:
        for c in model.members(owner):
            if c["@id"] in seen:
                continue
            seen.add(c["@id"])
            if c["@type"] in (
                "ConnectionUsage",
                "InterfaceUsage",
                "FlowUsage",
                "BindingConnectorAsUsage",
            ):
                ends = [model.get(x) for x in c.get("connectorEnd", [])]
                nodes = [_resolve(usage_nodes, model, e) for e in ends if e is not None]
                if len(nodes) == 2 and nodes[0] and nodes[1]:
                    edges.append(Edge("connection", nodes[0], nodes[1], model.name(c), c))
                elif (
                    omitted is not None and owner["@id"] in drawn
                ):  # owned by a drawn part, so in the view, but an end cannot be drawn; a
                    # connection merely leading out of the view is left out by the view
                    text = " ".join(str(c.get("sysx:sourceText", "")).split()) or model.name(c)
                    omitted.append(f"{text[:80]} (an end is not drawn)")
    return edges


def _resolve(usage_nodes: dict[tuple[str, ...], Node], model: Model, end: Element) -> Node | None:
    """The drawn part a connector end reaches: the shallowest whose path ends with the end's
    feature chain, compared by name (a chain names features of the parts' definitions)."""
    names = [model.name(e) for e in _end_path(model, end)]
    if not names:
        return None
    best: tuple[tuple[str, ...], Node] | None = None
    for key, node in usage_nodes.items():
        tail = [model.name(model.by_id[k]) for k in key[-len(names) :]]
        if tail == names and (best is None or len(key) < len(best[0])):
            best = (key, node)
    return best[1] if best else None


ACTIONS = ("ActionUsage", "PerformActionUsage")
CONTROL = {"DecisionNode": "decision", "MergeNode": "merge", "ForkNode": "fork", "JoinNode": "join"}


def _action(model: Model, view: Element, exposed: list[Element], config: dict[str, Any]) -> Diagram:
    """The exposed action def as a frame with its parameters as pins; its actions, control
    nodes (start, done, decide, merge, fork, join) and, where the view exposes them, the actions
    nested in an action, drawn inside it. Flows, bindings, successions and guarded successions
    (transitions) are drawn at every level."""
    ids = {e["@id"] for e in exposed}
    defs = [e for e in exposed if e["@type"] == "ActionDefinition"]
    # or an action usage drawn as the frame, as `action takePicture { ... }` in a package
    defs += [
        e for e in exposed if e["@type"] in ACTIONS and e.get("owner", {}).get("@id") not in ids
    ]
    if not defs:
        raise PrettyViewError(
            f"view {model.name(view)}: an action flow view must expose an action def or a "
            "top-level action"
        )
    root = defs[0]
    shown = {e["@id"] for e in exposed}
    frame = _node(model, root, config)
    frame.frame = True
    pins: dict[tuple[str, str], Pin] = {}
    params = _params(model, root)
    names = {model.name(p) for p in params}
    for t in model.types(root):  # a usage also has the parameters of its definition
        typed = model.get(t)
        if typed is not None:
            params += [p for p in _params(model, typed) if model.name(p) not in names]
    for p in params:
        side = "left" if p.get("direction") == "in" else "right"
        pin = Pin(
            frame, model.name(p), str(p.get("direction")), _param_label(model, p, config), side
        )
        pin.frame = True
        frame.pins.append(pin)
        pins[(root["@id"], pin.name)] = pin
    nodes: dict[str, Node] = {}
    edges: list[Edge] = []
    omitted: list[str] = []

    def fill(container: Node, owner: Element) -> None:
        for m in model.members(owner):
            if m["@type"] in ACTIONS:
                node = _node(model, m, config)
                node.compartments = _compartments(_own_rows(model, m, config), "action", config)
                node.parent = container
                container.children.append(node)
                nodes[m["@id"]] = node
                typed = [model.get(t) for t in model.types(m)]
                params = _params(model, m)
                names = {model.name(p) for p in params}
                if typed and typed[0] is not None:
                    params += [p for p in _params(model, typed[0]) if model.name(p) not in names]
                for p in params:
                    side = "left" if p.get("direction") == "in" else "right"
                    pin = Pin(node, model.name(p), str(p.get("direction")), model.name(p), side)
                    node.pins.append(pin)
                    pins[(m["@id"], pin.name)] = pin
                inner = [
                    x
                    for x in model.members(m)
                    if (x["@type"] in ACTIONS or x["@type"] in CONTROL) and x["@id"] in shown
                ]
                collapsed = model.name(m) in config.get("collapse", [])  # drawn as one box
                if inner and not collapsed:
                    fill(node, m)
                else:
                    _measure(node)
            elif m["@type"] in CONTROL:
                nodes[m["@id"]] = _control(container, m, CONTROL[m["@type"]])
        for m in model.members(owner):
            _connect(model, m, owner, container, nodes, pins, edges, omitted)

    fill(frame, root)
    _layout_action(
        frame,
        edges,
        max_width=float(config.get("max_width", PRESETS[config.get("preset") or "double"]))
        - 2 * MARGIN,
    )
    diagram = Diagram(view, "action", "", [frame], edges, width=frame.w, height=frame.h)
    diagram.omitted = omitted
    return diagram


def _control(container: Node, element: Element, shape: str) -> Node:
    node = Node(element, "", [], False, Style(), shape=shape)
    node.parent = container
    container.children.append(node)
    _measure(node)
    return node


def _connect(
    model: Model,
    m: Element,
    owner: Element,
    container: Node,
    nodes: dict[str, Node],
    pins: dict[tuple[str, str], Pin],
    edges: list[Edge],
    omitted: list[str],
) -> None:
    """The edge an owned flow, binding, succession or transition draws; one whose ends are
    not drawn (e.g. a flow into a fork's own parameter) is listed as omitted, not dropped."""
    text = " ".join(str(m.get("sysx:sourceText", "")).split()) or m["@type"]
    ends = [model.get(x) for x in m.get("connectorEnd", [])]

    def step(ref: Any) -> Node | None:
        """A drawn action or control node; ``start`` and ``done`` of the owner are made when
        first used."""
        if isinstance(ref, list):
            ref = ref[0] if ref else None
        key = ref.get("@id") if isinstance(ref, dict) else None
        if key in nodes:
            return nodes[key]
        name = model.library_name(ref) if key else ""
        for shape in ("start", "done"):
            if name == f"Actions::Action::{shape}":
                own = f"{owner['@id']}::{shape}"
                if own not in nodes:
                    synthetic = {"@id": own, "@type": shape.capitalize() + "Node", "owner": owner}
                    nodes[own] = _control(container, synthetic, shape)
                return nodes[own]
        return None

    if m["@type"] in ("FlowUsage", "SuccessionFlowUsage"):
        fa, fb = (_flow_end(model, e, pins) for e in ends)
        source = model.get(m.get("sourceOutputFeature"))
        item = model.type_label(source) if source else ""
        if fa and fb:
            edges.append(Edge("flow", fa, fb, item, m))
        else:
            omitted.append(f"{text} (an end is not a drawn pin)")
    elif m["@type"] == "BindingConnectorAsUsage":
        ba, bb = (_bind_end(model, e, pins, owner) for e in ends)
        if ba and bb:
            if (ba.frame and ba.direction == "out") or (not ba.frame and ba.direction == "in"):
                ba, bb = bb, ba
            edges.append(Edge("binding", ba, bb, "", m))
        else:
            omitted.append(f"{text} (an end is not a drawn pin)")
    elif m["@type"] == "SuccessionAsUsage":
        a, b = step(m.get("sourceFeature")), step(m.get("targetFeature"))
        if a and b:
            edges.append(Edge("succession", a, b, "", m))
    elif m["@type"] == "TransitionUsage":
        a, b = step(m.get("source")), step(m.get("target"))
        if m.get("sysx:isElse"):
            label = "[else]"
        elif m.get("guardExpression"):
            label = f"[{model.expression_text(model.get(m['guardExpression'][0]))}]"
        else:
            label = ""
        if a and b:
            edges.append(Edge("succession", a, b, label, m))


def _params(model: Model, definition: Element) -> list[Element]:
    return [m for m in model.members(definition) if m.get("direction") in ("in", "out", "inout")]


def _param_label(model: Model, p: Element, config: dict[str, Any]) -> str:
    """A frame parameter's label: name : Type, or the name alone with param_types false."""
    kind = model.type_label(p) if config.get("param_types", True) else ""
    return model.name(p) + (f" : {kind}" if kind else "")


def _flow_end(model: Model, end: Element | None, pins: dict[tuple[str, str], Pin]) -> Pin | None:
    if end is None:
        return None
    owner = _end_path(model, end)
    feature = next((model.get(f) for f in end.get("ownedFeature", [])), None)
    if not owner or feature is None:
        return None
    return pins.get((owner[-1]["@id"], model.name(feature)))


def _bind_end(
    model: Model, end: Element | None, pins: dict[tuple[str, str], Pin], root: Element
) -> Pin | None:
    if end is None:
        return None
    path = _end_path(model, end)
    if len(path) >= 2:  # a parameter of an action, nested as deep as the chain goes
        return pins.get((path[-2]["@id"], model.name(path[-1])))
    if len(path) == 1:  # a parameter of the owner itself
        return pins.get((root["@id"], model.name(path[0])))
    return None


def _order_by_routes(diagram: Diagram) -> None:
    """Crossing reduction for an action flow view: try the orders of the pins on each side of
    each action that has two or more (every combination when there are at most 64, else one
    side at a time), route each, and keep the one that crosses least, then bends least, then
    is shortest."""
    frame = diagram.roots[0]

    def score() -> tuple[int, int, float]:
        _layout_action(frame, diagram.edges, keep_order=True)
        diagram.problems = []
        route(diagram, thorough=False)  # one routing order per trial; build() routes fully
        bends = sum(max(0, len(e.points) - 2) for e in diagram.edges)
        length = sum(
            abs(p[0] - q[0]) + abs(p[1] - q[1])
            for e in diagram.edges
            for p, q in zip(e.points, e.points[1:], strict=False)
        )
        return crossings(diagram), bends, round(length, 1)

    sides = []
    for node in frame.children:
        for side in ("left", "right"):
            group = [p for p in node.pins if p.side == side]
            if len(group) >= 2:
                sides.append((node, side, list(itertools.permutations(group))))

    def apply(combo: list[tuple[Pin, ...]]) -> None:
        for (node, side, _), order in zip(sides, combo, strict=True):
            rest = [p for p in node.pins if p.side != side]
            node.pins = [*order, *rest] if side == "left" else [*rest, *order]

    start = [options[0] for _, _, options in sides]
    if math.prod(len(o) for _, _, o in sides) > 64 or any(c.children for c in frame.children):
        return  # too many to route each; the barycentre order stands
    if math.prod(len(o) for _, _, o in sides) <= 64:
        combos = [list(c) for c in itertools.product(*(o for _, _, o in sides))]
    else:
        combos = [start]
        for k, (_, _, options) in enumerate(sides):
            combos += [start[:k] + [order] + start[k + 1 :] for order in options[1:24]]
    best: tuple[tuple[int, int, float], int] | None = None
    for index, combo in enumerate(combos):
        apply(combo)
        trial = (score(), index)
        if best is None or trial < best:
            best = trial
    apply(combos[best[1]] if best else start)
    _layout_action(frame, diagram.edges, keep_order=True)
    diagram.problems = []
    diagram.width, diagram.height = frame.w, frame.h


def _drawn_on_rows(config: dict[str, Any], index: int) -> bool:
    """A compartment row shows a mapping's dash, fill, pill or keyword, never its family."""
    look = config.get("mappings", [])[index].get("style", {})
    return any(look.get(k) for k in ("dash", "fill", "pill", "keyword"))


def _wrap_layers(
    nodes: list[Node], pairs: list[tuple[int, int]], room: float, gap_main: float, gap_cross: float
) -> tuple[float, float]:
    """Layers top to bottom as _place_layers places them, but a layer wider than room is
    broken into rows, each centred."""
    order = _order(_ranks(nodes, pairs), pairs)
    rows: list[list[Node]] = []
    for layer in order:
        row: list[Node] = []
        used = 0.0
        for i in layer:
            n = nodes[i]
            if row and used + gap_cross + n.w > room:
                rows.append(row)
                row, used = [], 0.0
            used += (gap_cross if row else 0.0) + n.w
            row.append(n)
        rows.append(row)
    widths = [sum(n.w for n in r) + gap_cross * (len(r) - 1) for r in rows]
    span = max(widths)
    y = 0.0
    for r, w in zip(rows, widths, strict=True):
        x = (span - w) / 2
        for n in r:
            _move(n, x, y)
            x += n.w + gap_cross
        y += max(n.h for n in r) + gap_main
    return span, y - gap_main
