"""What is drawn: boxes, pins, edges, the diagram."""

from __future__ import annotations

from dataclasses import dataclass, field

from prettyview.common import PIN, Element, Point, Rect
from prettyview.style import Style


@dataclass
class Row:
    text: str
    element: Element
    style: Style


@dataclass
class Pin:
    owner: Node
    name: str
    direction: str  # in | out
    label: str
    side: str = "left"
    x: float = 0.0
    y: float = 0.0
    frame: bool = False
    fixed_side: str = ""  # a frame parameter's side, chosen by the layout search
    label_at: Rect | None = None  # where a layout engine put the label (else the default)

    def rect(self) -> Rect:
        return (self.x - PIN / 2, self.y - PIN / 2, self.x + PIN / 2, self.y + PIN / 2)


@dataclass
class Node:
    element: Element
    keyword: str
    lines: list[str]
    definition: bool
    style: Style
    compartments: list[tuple[str, list[Row]]] = field(default_factory=list)
    children: list[Node] = field(default_factory=list)
    pins: list[Pin] = field(default_factory=list)
    parent: Node | None = None
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    header: float = 0.0
    frame: bool = False
    shape: str = ""  # a control node: start, done, decision, merge, fork or join
    pins_right: set[str] = field(default_factory=set)  # top/bottom sides whose pins sit right
    text_dy: float = 0.0  # the name and compartments start this far down (labels above them)

    def rect(self) -> Rect:
        return (self.x, self.y, self.x + self.w, self.y + self.h)

    def ancestors(self) -> list[Node]:
        out, node = [], self.parent
        while node is not None:
            out.append(node)
            node = node.parent
        return out

    def walk(self) -> list[Node]:
        out = [self]
        for child in self.children:
            out += child.walk()
        return out


@dataclass
class Edge:
    kind: str  # composition | typing | connection | flow | succession | binding
    source: Node | Pin
    target: Node | Pin
    label: str = ""
    element: Element | None = None
    points: list[Point] = field(default_factory=list)
    label_rect: Rect | None = None
    label_lines: list[str] = field(default_factory=list)


@dataclass
class Diagram:
    view: Element
    kind: str
    title: str
    roots: list[Node]
    edges: list[Edge]
    legend: list[int] = field(default_factory=list)
    width: float = 0.0
    height: float = 0.0
    problems: list[str] = field(default_factory=list)
    junctions: list[Point] = field(default_factory=list)
    omitted: list[str] = field(default_factory=list)
    figure: tuple[float, float] | None = None  # the drawn figure's size, once drawn
    engine: dict[str, str] = field(
        default_factory=lambda: {"name": "builtin"}
    )  # the layout  # model elements the view could not draw


def _all_nodes(diagram: Diagram) -> list[Node]:
    return [n for root in diagram.roots for n in root.walk()]
