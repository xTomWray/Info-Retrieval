"""Layout by ELK (Eclipse Layout Kernel, "layered"), run by elkjs through a small Node shim.

The only module that knows about ELK. It turns a built Diagram (sizes measured by PrettyView,
pins, edges, labels) into an ELK JSON graph, runs `node prettyview/elk/layout.js`, and reads
back positions, bend points, label positions and junction points. Everything else (notation,
drawing, checks, themes) stays PrettyView's. Selected with ``"layout": "elk"`` in the config;
``"builtin"`` keeps PrettyView's own placement and router.

Node is needed only to render with this backend; elkjs is pinned in prettyview/elk/package.json
and package-lock.json (``npm ci --prefix prettyview/elk``), and its version and integrity hash
are recorded in each figure's metadata. ELK is given a fixed random seed: same graph, same
layout.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

from prettyview.common import MARGIN, NAME, PAD, PIN, PIN_STEP, SMALL, PrettyViewError, text_width
from prettyview.diagram import Diagram, Edge, Node, Pin

SHIM = Path(__file__).parent / "elk" / "layout.js"
LOCK = Path(__file__).parent / "elk" / "package-lock.json"
E = "org.eclipse.elk."
LABEL_H = SMALL * 1.25 + 1
PAGE = 690.0  # pt: the text height of an IEEE page, less a caption


def engine() -> dict[str, str]:
    """Name, version and integrity hash of the pinned elkjs, for the figure's metadata."""
    try:
        lock = json.loads(LOCK.read_text(encoding="utf-8"))
        package = lock["packages"]["node_modules/elkjs"]
    except (OSError, ValueError, KeyError) as error:
        raise PrettyViewError(f"{LOCK}: cannot read the pinned elkjs version: {error}") from error
    return {"name": "elkjs", "version": package["version"], "integrity": package["integrity"]}


def layout(diagram: Diagram, room: float, paper: bool = True) -> None:
    """Place and route a built diagram with ELK. General views run top to bottom; the others
    are laid out left to right and top to bottom, and the one kept is the first that fits the
    width, then has fewer crossings, then the smaller area."""
    from prettyview.check import crossings

    sizes = {id(n): (n.w, n.h, n.header) for r in diagram.roots for n in r.walk()}
    diagram.sizes = sizes  # type: ignore[attr-defined]
    if diagram.kind == "general":
        _run(diagram, "DOWN")
        return
    from prettyview.check import check

    scores = []
    for flows in (("RIGHT", "RIGHT"), ("DOWN", "RIGHT"), ("DOWN", "DOWN"), ("RIGHT", "DOWN")):
        try:
            _run(diagram, *flows)
        except Unroutable:
            scores.append((True, 10**6, True, True, 10**6, math.inf, flows))  # never chosen
            continue
        fits = diagram.width <= room + 0.01
        tall = paper and diagram.height > PAGE
        problems = len(check(diagram, None))
        area = diagram.width * diagram.height
        # on screen, left to right is preferred; on paper, what fits the page
        across = not paper and flows[0] != "RIGHT"
        scores.append((not fits, problems, tall, across, crossings(diagram), area, flows))
    best = min(scores)[-1]
    if best != scores[-1][-1]:  # the diagram holds the last candidate run
        _run(diagram, *best)


def _run(diagram: Diagram, direction: str, inner: str | None = None) -> None:
    """One ELK run: the outer level flows in direction, bodies nested in it in inner."""
    inner = inner or direction
    diagram.junctions = []  # nothing from an earlier run survives into this one
    sizes = getattr(diagram, "sizes", {})
    for n0 in [n for r in diagram.roots for n in r.walk()]:
        n0.w, n0.h, n0.header = sizes.get(id(n0), (n0.w, n0.h, n0.header))
        n0.text_dy = 0.0
        for p0 in n0.pins:
            p0.label_at = None
    ids: dict[int, str] = {}
    pins: dict[str, Pin] = {}
    nodes: dict[str, Node] = {}

    def port_side(p: Pin, flow: str) -> str:
        if flow == "DOWN":
            p.side = "top" if p.direction == "in" else "bottom"
            return "NORTH" if p.direction == "in" else "SOUTH"
        p.side = "left" if p.direction == "in" else "right"
        return "WEST" if p.direction == "in" else "EAST"

    def build(n: Node, flow: str, depth: int) -> dict[str, Any]:
        """n placed in a level that flows in flow; its own children flow in direction (the
        top frame) or inner (a nested body)."""
        key = f"n{len(nodes)}"
        ids[id(n)] = key
        nodes[key] = n
        options: dict[str, str] = {}
        out: dict[str, Any] = {"id": key, "layoutOptions": options}
        sides = [port_side(p, flow) for p in n.pins]
        if n.children:
            own = direction if depth == 0 else inner
            options[E + "direction"] = own
            row = SMALL * 1.25 + 4
            labels = {
                side: [text_width(p.label, SMALL) for p in n.pins if p.side == side]
                for side in ("left", "right")
            }
            left = max(labels["left"]) + 16 if labels["left"] else PAD + 6
            right = max(labels["right"]) + 16 if labels["right"] else PAD + 6
            topped = any(p.side == "top" for p in n.pins)
            n.text_dy = row if topped else 0.0  # the name goes below the row of pin labels
            top = n.header + 10 + (row if topped else 0)
            bottom = PAD + 8 + (row if any(p.side == "bottom" for p in n.pins) else 0)
            options[E + "padding"] = (
                f"[top={top:.2f},left={left:.2f},bottom={bottom:.2f},right={right:.2f}]"
            )
            out["children"] = [build(c, own, depth + 1) for c in n.children]
        else:
            out["width"], out["height"] = n.w, n.h
        if n.pins:
            ports = []
            if n.children:  # a frame or an action with a body: ELK places them on their side
                options[E + "portConstraints"] = "FIXED_SIDE"
                options[E + "portLabels.placement"] = "INSIDE"  # labels inside the frame
                for p, side in zip(n.pins, sides, strict=True):
                    pk = f"p{len(pins)}"
                    pins[pk] = p
                    ports.append(
                        {
                            "id": pk,
                            "width": PIN,
                            "height": PIN,
                            "labels": [_label(p)],
                            "layoutOptions": {
                                E + "port.side": side,
                                E + "port.borderOffset": str(-PIN / 2),
                            },
                        }
                    )
            else:  # a leaf action: its pins stay below its name and compartments, in order
                options[E + "portConstraints"] = "FIXED_POS"
                _leaf_pins(n)
                out["width"], out["height"] = n.w, n.h
                for p in n.pins:
                    pk = f"p{len(pins)}"
                    pins[pk] = p
                    ports.append(
                        {
                            "id": pk,
                            "width": PIN,
                            "height": PIN,
                            "x": p.x - PIN / 2,
                            "y": p.y - PIN / 2,
                        }
                    )
            out["ports"] = ports
        return out

    root_options = {
        E + "algorithm": "layered",
        E + "direction": direction,
        # one direction everywhere: laid out across the hierarchy, crossings minimised over
        # it; mixed directions: each body apart, its edges declared in it
        E + "hierarchyHandling": "INCLUDE_CHILDREN" if inner == direction else "SEPARATE_CHILDREN",
        E + "edgeRouting": "ORTHOGONAL",
        E + "randomSeed": "1",
        E + "spacing.nodeNode": "14",
        E + "layered.spacing.nodeNodeBetweenLayers": "28",
        E + "spacing.edgeNode": str(MARGIN + 2),
        E + "spacing.edgeEdge": "6",
        E + "layered.spacing.edgeNodeBetweenLayers": str(MARGIN + 2),
        E + "layered.spacing.edgeEdgeBetweenLayers": "6",
        E + "spacing.edgeLabel": "2",
        E + "edgeLabels.placement": "CENTER",
        E + "layered.considerModelOrder.strategy": "NODES_AND_EDGES",
        E + "layered.thoroughness": "20",
        E + "padding": "[top=0,left=0,bottom=0,right=0]",
    }
    children = [build(r, direction, 0) for r in diagram.roots]

    def inherit(g: dict[str, Any]) -> None:  # ELK reads spacing per parent node
        for c in g.get("children", []):
            if c.get("children"):
                for key, value in root_options.items():
                    if "spacing" in key or "edgeLabels" in key:
                        c["layoutOptions"].setdefault(key, value)
                inherit(c)

    inherit({"children": children})
    graph: dict[str, Any] = {"id": "root", "layoutOptions": root_options, "children": children}
    holders: dict[str, dict[str, Any]] = {}

    def index(g: dict[str, Any]) -> None:
        holders[g["id"]] = g
        for c in g.get("children", []):
            index(c)

    index(graph)
    for k, e in enumerate(diagram.edges):

        def end(x: Node | Pin) -> str:
            if isinstance(x, Pin):
                return next(key for key, p in pins.items() if p is x)
            return ids[id(x)]

        edge: dict[str, Any] = {
            "id": f"e{k}",
            "sources": [end(e.source)],
            "targets": [end(e.target)],
        }
        if e.label:
            edge["labels"] = [
                {"text": e.label, "width": text_width(e.label, SMALL) + 4, "height": LABEL_H}
            ]
        holders[_container(e, ids)].setdefault("edges", []).append(edge)
    result = _call(graph)

    absolute: dict[str, tuple[float, float]] = {"root": (0.0, 0.0)}

    def place(g: dict[str, Any], ox: float, oy: float) -> None:
        for c in g.get("children", []):
            x, y = ox + c["x"], oy + c["y"]
            absolute[c["id"]] = (x, y)
            n = nodes[c["id"]]
            n.x, n.y, n.w, n.h = x, y, c["width"], c["height"]
            for port in c.get("ports", []):
                p = pins[port["id"]]
                inside = not n.children and p.side in ("top", "bottom")
                px, py = x + port["x"], y + port["y"]
                p.x, p.y = px + PIN / 2, py + PIN / 2
                lab = (port.get("labels") or [{}])[0]
                if inside:
                    w, h = text_width(p.label, SMALL), SMALL * 1.25
                    lx = p.x + PIN / 2 + 1.5
                    ly = p.y + PIN / 2 + 1 if p.side == "top" else p.y - PIN / 2 - 1 - h
                    p.label_at = (lx, ly, lx + w, ly + h)
                elif "x" in lab:  # label coordinates are relative to the port
                    lx, ly = px + lab["x"], py + lab["y"]
                    p.label_at = (lx, ly, lx + lab["width"], ly + lab["height"])
            place(c, x, y)

    place(result, 0.0, 0.0)
    for laid in _all_edges(result):
        edge_obj = diagram.edges[int(laid["id"][1:])]
        ox, oy = absolute.get(laid.get("container", laid["_holder"]), (0.0, 0.0))
        if not laid.get("sections"):  # not routed: an edge across bodies laid out apart
            raise Unroutable(laid["id"])
        section = laid["sections"][0]
        points = [section["startPoint"], *section.get("bendPoints", []), section["endPoint"]]
        pts = [(ox + q["x"], oy + q["y"]) for q in points]
        edge_obj.points = _snap(pts, edge_obj)
        labels = laid.get("labels", [])
        if labels and edge_obj.label:
            lab = labels[0]
            x, y = ox + lab["x"], oy + lab["y"]
            edge_obj.label_rect = (x, y, x + lab["width"], y + lab["height"])
            edge_obj.label_lines = [edge_obj.label]
        diagram.junctions += [
            (round(ox + j["x"], 2), round(oy + j["y"], 2)) for j in laid.get("junctionPoints", [])
        ]
    diagram.junctions = sorted(set(diagram.junctions))
    diagram.width = max([n.x + n.w for n in diagram.roots] or [0.0])
    diagram.height = max([n.y + n.h for n in diagram.roots] or [0.0])
    diagram.problems = []


class Unroutable(Exception):
    """A candidate layout left an edge without a route."""


def _label(p: Pin) -> dict[str, Any]:
    return {"text": p.label, "width": text_width(p.label, SMALL), "height": SMALL * 1.25}


def _leaf_pins(n: Node) -> None:
    """Pins of a leaf action, relative to the box: inputs on one side, outputs on the other,
    below its name and compartments."""
    for side in ("left", "right", "top", "bottom"):
        group = [p for p in n.pins if p.side == side]
        for k, p in enumerate(group):
            if side in ("left", "right"):
                p.x = 0.0 if side == "left" else n.w
                p.y = n.header + PIN_STEP * (k + 1) - 2
            else:
                p.x = 8 + PIN / 2 + sum(text_width(q.label, SMALL) + PIN + 12 for q in group[:k])
                p.y = 0.0 if side == "top" else n.h
    if any(p.side in ("top", "bottom") for p in n.pins):
        # labels of top and bottom pins go inside the box: a row above the name for the
        # inputs, a row above the bottom border for the outputs
        row = SMALL * 1.25 + 3
        if any(p.side == "top" for p in n.pins):
            n.text_dy = row
            n.h += row
            n.header += row
        if any(p.side == "bottom" for p in n.pins):
            n.h += row
        width = max(
            sum(text_width(q.label, SMALL) + PIN + 12 for q in n.pins if q.side == side) + 8
            for side in ("top", "bottom")
        )
        n.w = max(n.w, width)
        for p in n.pins:
            if p.side == "bottom":
                p.y = n.h


def _snap(points: list[tuple[float, float]], edge: Edge) -> list[tuple[float, float]]:
    """End a line at the centre of a pin, keeping its first and last segments straight."""
    out = list(points)
    for index, end in ((0, edge.source), (-1, edge.target)):
        if not isinstance(end, Pin) or len(out) < 2:
            continue
        neighbour = 1 if index == 0 else -2
        (x, y), (nx, ny) = out[index], out[neighbour]
        out[index] = (end.x, end.y)
        if abs(y - ny) < 1e-6:  # horizontal end segment: keep it level with the pin
            out[neighbour] = (nx, end.y)
        elif abs(x - nx) < 1e-6:
            out[neighbour] = (end.x, ny)
    return [(round(x, 4), round(y, 4)) for x, y in out]


def _all_edges(g: dict[str, Any]) -> list[dict[str, Any]]:
    """Every laid-out edge, each marked with the node it was declared in."""
    out = [{**e, "_holder": g["id"]} for e in g.get("edges", [])]
    for c in g.get("children", []):
        out += _all_edges(c)
    return out


def _container(edge: Edge, ids: dict[int, str]) -> str:
    """The ELK node an edge belongs in: the innermost box holding both ends, or the box
    itself when the edge joins its own pin to something inside it."""

    def anchor(x: Node | Pin) -> Node:
        return x.owner if isinstance(x, Pin) else x

    a, b = anchor(edge.source), anchor(edge.target)
    chain_a = [a, *a.ancestors()]
    for n in [b, *b.ancestors()]:
        if n in chain_a:
            holder = n.parent if n in (a, b) and not (a is not b) else n
            if n in (a, b) and a is not b:
                holder = n  # one end is the box, the other inside it
            return ids[id(holder)] if holder is not None else "root"
    return "root"


def _call(graph: dict[str, Any]) -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        raise PrettyViewError('layout "elk" needs Node (node) on the PATH')
    if not (SHIM.parent / "node_modules" / "elkjs").is_dir():
        raise PrettyViewError(f'layout "elk" needs elkjs: run npm ci --prefix {SHIM.parent}')
    done = subprocess.run(
        [node, str(SHIM)], input=json.dumps(graph), capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise PrettyViewError(f"ELK layout failed: {done.stderr.strip()[:500]}")
    result: dict[str, Any] = json.loads(done.stdout)
    return result


_ = NAME  # text sizes come from the measured nodes
