"""Building the diagram of a view: general, interconnection and action flow."""

from __future__ import annotations

from typing import Any

from prettyview.common import (
    GAP_X,
    GAP_Y,
    MARGIN,
    NAME,
    PRESETS,
    SMALL,
    Element,
    PrettyViewError,
    text_width,
)
from prettyview.diagram import Diagram, Edge, Node, Pin, Row, _all_nodes
from prettyview.layout import _layout_action, _layout_container, _measure, _place_layers
from prettyview.model import COMPARTMENTS, Model
from prettyview.routing import place_labels, route
from prettyview.style import style_of


def _label(model: Model, e: Element, config: dict[str, Any], with_type: bool = True) -> str:
    short = model.short(e) if config.get("short_names") else ""
    text = (f"<'{short}'> " if short else "") + model.name(e)
    kind = model.type_label(e) if with_type and not model.is_definition(e) else ""
    return text + (f" : {kind}" if kind else "") + (model.multiplicity(e) if with_type else "")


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


def build(model: Model, view: Element, config: dict[str, Any]) -> Diagram:
    kind = model.view_kind(view)
    exposed = model.exposed(view)
    title = f"{kind} view  {model.name(view)}"
    if kind == "general":
        diagram = _general(model, view, exposed, config)
    elif kind == "interconnection":
        diagram = _interconnection(model, view, exposed, config)
    else:
        diagram = _action(model, view, exposed, config)
    diagram.title = title
    route(diagram)
    place_labels(diagram)
    diagram.legend = sorted(
        {i for n in _all_nodes(diagram) for i in n.style.legend}
        | {
            i
            for n in _all_nodes(diagram)
            for c in n.compartments
            for r in c[1]
            for i in r.style.legend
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
                    Row(_label(model, m, config), m, style_of(model, m, config))
                )
                for t in model.types(m):
                    target = by_id.get(t.get("@id"))
                    if target is not None and target is not node:
                        edges.append(Edge("composition", node, target, model.name(m), m))
                        pairs.append((index, nodes.index(target)))
        node.compartments = list(groups.items())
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
    roots = [e for e in exposed if e["@type"] == "PartDefinition"]
    roots = [
        r
        for r in roots
        if not any(
            model.get(t) is r for e in roots for m in model.members(e) for t in model.types(m)
        )
    ] or roots[:1]
    frame, edges = _frame_of_parts(model, roots[0], config)
    return Diagram(view, "interconnection", "", [frame], edges, width=frame.w, height=frame.h)


def _parts(model: Model, e: Element) -> list[Element]:
    return [m for m in model.members(e) if m["@type"] in ("PartUsage", "PortUsage")]


def _frame_of_parts(model: Model, root: Element, config: dict[str, Any]) -> tuple[Node, list[Edge]]:
    frame = _node(model, root, config)
    frame.frame = True
    usage_nodes: dict[tuple[str, ...], Node] = {}

    def grow(parent: Node, owner: Element, path: tuple[str, ...], depth: int) -> None:
        for m in _parts(model, owner):
            node = _node(model, m, config)
            node.parent = parent
            parent.children.append(node)
            key = (*path, m["@id"])
            usage_nodes[key] = node
            typed = [model.get(t) for t in model.types(m)]
            inner = [t for t in typed if t is not None and _parts(model, t)]
            if depth < 4 and (inner or _parts(model, m)):
                grow(node, inner[0] if inner else m, key, depth + 1)
            if not node.children:
                _measure(node)

    grow(frame, root, (), 0)
    edges: list[Edge] = []
    for c in model.members(root):
        if c["@type"] in (
            "ConnectionUsage",
            "InterfaceUsage",
            "FlowUsage",
            "BindingConnectorAsUsage",
        ):
            ends = [model.get(x) for x in c.get("connectorEnd", [])]
            nodes = [_resolve(usage_nodes, model, e) for e in ends if e is not None]
            if len(nodes) == 2 and nodes[0] and nodes[1]:
                label = model.name(c)
                edges.append(Edge("connection", nodes[0], nodes[1], label, c))
    _layout_container(frame, edges, float(config.get("max_width", PRESETS["double"])) - 2 * MARGIN)
    return frame, edges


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


def _action(model: Model, view: Element, exposed: list[Element], config: dict[str, Any]) -> Diagram:
    defs = [e for e in exposed if e["@type"] == "ActionDefinition"]
    if not defs:
        raise PrettyViewError(
            f"view {model.name(view)}: an action flow view must expose an action def"
        )
    root = defs[0]
    frame = _node(model, root, config)
    frame.frame = True
    pins: dict[tuple[str, str], Pin] = {}
    for p in _params(model, root):
        pin = Pin(
            frame,
            model.name(p),
            str(p.get("direction")),
            _param_label(model, p),
            "left" if p.get("direction") == "in" else "right",
            frame=True,
        )
        frame.pins.append(pin)
        pins[(root["@id"], pin.name)] = pin
    actions = [
        m for m in model.members(root) if m["@type"] in ("ActionUsage", "PerformActionUsage")
    ]
    for a in actions:
        node = _node(model, a, config)
        node.parent = frame
        frame.children.append(node)
        typed = [model.get(t) for t in model.types(a)]
        for p in _params(model, typed[0]) if typed and typed[0] else []:
            pin = Pin(
                node,
                model.name(p),
                str(p.get("direction")),
                model.name(p),
                "left" if p.get("direction") == "in" else "right",
            )
            node.pins.append(pin)
            pins[(a["@id"], pin.name)] = pin
        _measure(node)
        node.w += (
            max([text_width(p.label, SMALL) for p in node.pins] or [0]) * 0
        )  # labels sit outside
    edges: list[Edge] = []
    by_id = {n.element["@id"]: n for n in frame.children}
    for m in model.members(root):
        ends = [model.get(x) for x in m.get("connectorEnd", [])]
        if m["@type"] == "FlowUsage":
            fa, fb = (_flow_end(model, e, pins) for e in ends)
            item = (
                model.type_label(model.get(m.get("sourceOutputFeature")) or {})
                if m.get("sourceOutputFeature")
                else ""
            )
            if fa and fb:
                edges.append(Edge("flow", fa, fb, item, m))
        elif m["@type"] == "BindingConnectorAsUsage":
            ba, bb = (_bind_end(model, e, pins, root) for e in ends)
            if ba and bb:
                if ba.frame and ba.direction == "out" or (not ba.frame and ba.direction == "in"):
                    ba, bb = bb, ba
                edges.append(Edge("binding", ba, bb, "", m))
        elif m["@type"] == "SuccessionAsUsage":
            a2 = by_id.get((m.get("sourceFeature") or {}).get("@id", ""))
            b2 = by_id.get(((m.get("targetFeature") or [{}])[0]).get("@id", ""))
            if a2 and b2:
                edges.append(Edge("succession", a2, b2, "", m))
    _layout_action(frame, edges)
    return Diagram(view, "action", "", [frame], edges, width=frame.w, height=frame.h)


def _params(model: Model, definition: Element) -> list[Element]:
    return [m for m in model.members(definition) if m.get("direction") in ("in", "out", "inout")]


def _param_label(model: Model, p: Element) -> str:
    kind = model.type_label(p)
    return model.name(p) + (f" : {kind}" if kind else "")


def _flow_end(model: Model, end: Element | None, pins: dict[tuple[str, str], Pin]) -> Pin | None:
    if end is None:
        return None
    owner = _end_path(model, end)
    feature = next((model.get(f) for f in end.get("ownedFeature", [])), None)
    if not owner or feature is None:
        return None
    return pins.get((owner[0]["@id"], model.name(feature)))


def _bind_end(
    model: Model, end: Element | None, pins: dict[tuple[str, str], Pin], root: Element
) -> Pin | None:
    if end is None:
        return None
    path = _end_path(model, end)
    if len(path) == 2:
        return pins.get((path[0]["@id"], model.name(path[1])))
    if len(path) == 1:
        return pins.get((root["@id"], model.name(path[0])))
    return None
