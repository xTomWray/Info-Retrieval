"""PrettyView: print-quality SVG diagrams of the views of a validated SysML v2 model.

PrettyView is a renderer, not a parser. Its input is the JSON element export a validating tool
wrote for the model (OpenSysML ``-convert api-json``), that tool's library-references side file,
and a *stamp* binding the export to the validator and to the sha256 of the ``.sysml`` sources.
It refuses anything else. The views drawn are the model's own ``view`` usages: their kind (from
the ``render`` member or the standard view definition they are typed by), their ``expose``
memberships and their ``filter`` conditions decide what is drawn. Layout is automatic and
deterministic: the same input gives a byte-identical SVG.

User metadata is drawn through a declarative mapping in a small JSON config, for example::

    {"mappings": [{"when": {"metadata": "Storage", "feature": "store", "equals": "bucket"},
                   "style": {"dash": true}, "legend": "kept in the bucket"}]}

Command line: ``python -m prettyview --help``.
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__version__ = "0.1.0"
STAMP_FORMAT = "prettyview-stamp/1"

Element = dict[str, Any]
Point = tuple[float, float]
Rect = tuple[float, float, float, float]  # x0, y0, x1, y1


class PrettyViewError(Exception):
    """An input PrettyView will not draw, or a figure that fails its checks."""


# ---- input ------------------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PrettyViewError(f"{path}: cannot read JSON: {error}") from error


def read_export(path: Path) -> list[Element]:
    """The elements of a validator's JSON export; anything else is refused."""
    data = _read_json(path)
    if not isinstance(data, list) or not data:
        raise PrettyViewError(f"{path}: not a model export (expected a JSON array of elements)")
    for element in data:
        if not (
            isinstance(element, dict)
            and isinstance(element.get("@id"), str)
            and isinstance(element.get("@type"), str)
        ):
            raise PrettyViewError(f"{path}: not a model export (an entry lacks @id or @type)")
    if not any(e["@type"] == "Package" and e.get("sysx:sourceLanguage") for e in data):
        raise PrettyViewError(
            f"{path}: not a validator export (no package read from a source file); "
            "PrettyView draws only what a validating tool exported"
        )
    return data


def make_stamp(
    export: Path, library: Path, sources: list[Path], validator: str, version: str
) -> dict[str, Any]:
    """Bind an export to its validator and to the sha256 of each source it was produced from."""
    documents = sorted(
        {e["sysx:sourceDocument"] for e in read_export(export) if e.get("sysx:sourceDocument")}
    )
    given = sorted(str(p) for p in sources)
    if documents and documents != given:  # a one-file export names no document
        raise PrettyViewError(
            f"the export was produced from {documents}, not from the sources given: {given}"
        )
    if not isinstance(_read_json(library), list):
        raise PrettyViewError(f"{library}: not a library-references file")
    return {
        "format": STAMP_FORMAT,
        "validator": {"name": validator, "version": version},
        "export": {"file": export.name, "sha256": sha256_file(export)},
        "library_references": {"file": library.name, "sha256": sha256_file(library)},
        "sources": [{"path": str(p), "sha256": sha256_file(p)} for p in sorted(sources)],
    }


def load(export: Path, stamp: Path | None = None) -> Model:
    """Read a stamped export; refuse it when the stamp does not match it byte for byte."""
    stamp = stamp or export.with_name(export.stem + ".stamp.json")
    record = _read_json(stamp)
    if not isinstance(record, dict) or record.get("format") != STAMP_FORMAT:
        raise PrettyViewError(f"{stamp}: not a PrettyView stamp ({STAMP_FORMAT})")
    if sha256_file(export) != record["export"]["sha256"]:
        raise PrettyViewError(f"{export}: does not match its stamp {stamp} (sha256 differs)")
    library = stamp.parent / record["library_references"]["file"]
    if sha256_file(library) != record["library_references"]["sha256"]:
        raise PrettyViewError(f"{library}: does not match its stamp {stamp} (sha256 differs)")
    return Model(read_export(export), _read_json(library), record)


# ---- the model, as the export states it --------------------------------------------------------

KEYWORDS = {
    "Package": "package",
    "PartDefinition": "part def",
    "PartUsage": "part",
    "ItemDefinition": "item def",
    "ItemUsage": "item",
    "ActionDefinition": "action def",
    "ActionUsage": "action",
    "PerformActionUsage": "perform action",
    "PortDefinition": "port def",
    "PortUsage": "port",
    "AttributeDefinition": "attribute def",
    "AttributeUsage": "attribute",
    "ConnectionDefinition": "connection def",
    "ConnectionUsage": "connection",
    "InterfaceUsage": "interface",
    "EnumerationDefinition": "enum def",
    "MetadataDefinition": "metadata def",
    "OccurrenceUsage": "occurrence",
    "StateDefinition": "state def",
    "StateUsage": "state",
    "RequirementDefinition": "requirement def",
    "RequirementUsage": "requirement",
    "ConstraintUsage": "constraint",
    "CalculationUsage": "calc",
    "ViewUsage": "view",
}
COMPARTMENTS = {  # usage type -> compartment title in a definition's box
    "PartUsage": "parts",
    "ItemUsage": "items",
    "PortUsage": "ports",
    "ActionUsage": "actions",
    "AttributeUsage": "attributes",
    "ConnectionUsage": "connections",
}
VIEW_KINDS = {
    "GeneralView": "general",
    "InterconnectionView": "interconnection",
    "ActionFlowView": "action",
    "asInterconnectionDiagram": "interconnection",
    "asTreeDiagram": "general",
}


class Model:
    def __init__(self, elements: list[Element], library: list[Element], stamp: dict[str, Any]):
        self.elements = elements
        self.by_id = {e["@id"]: e for e in elements}
        self.library = {x["@id"]: x.get("qualifiedName", x["@id"]) for x in library}
        self.stamp = stamp

    def get(self, ref: Any) -> Element | None:
        key = ref.get("@id") if isinstance(ref, dict) else ref
        return self.by_id.get(key) if isinstance(key, str) else None

    def ref_name(self, ref: Any) -> str:
        """Name of a model element, or the last segment of a library element's name."""
        element = self.get(ref)
        if element is not None:
            return self.name(element)
        key = ref.get("@id") if isinstance(ref, dict) else str(ref)
        return str(self.library.get(key, key)).split("::")[-1]

    def library_name(self, ref: Any) -> str:
        key = ref.get("@id") if isinstance(ref, dict) else str(ref)
        element = self.by_id.get(key)
        return str(element.get("qualifiedName", "") if element else self.library.get(key, ""))

    @staticmethod
    def name(e: Element) -> str:
        return str(e.get("declaredName") or e.get("name") or "")

    @staticmethod
    def short(e: Element) -> str:
        return str(e.get("declaredShortName") or e.get("shortName") or "")

    def members(self, e: Element) -> list[Element]:
        return [m for m in (self.get(r) for r in e.get("ownedMember", [])) if m is not None]

    def relationships(self, e: Element) -> list[Element]:
        return [r for r in (self.get(x) for x in e.get("ownedRelationship", [])) if r is not None]

    def types(self, e: Element) -> list[Any]:
        """The types the element declares itself; else the types the export derived for it."""
        own = [
            r["type"]
            for r in self.relationships(e)
            if r["@type"] == "FeatureTyping" and r.get("type")
        ]
        return own or list(e.get("type", []))

    def type_label(self, e: Element) -> str:
        names = [self.ref_name(t) for t in self.types(e)]
        return ", ".join(n for n in names if n)

    def multiplicity(self, e: Element) -> str:
        for m in self.members(e):
            if m["@type"] == "MultiplicityRange":
                bounds = [self._literal(self.get(b)) for b in m.get("bound", [])] or [
                    self._literal(self.get(m.get("lowerBound"))),
                    self._literal(self.get(m.get("upperBound"))),
                ]
                parts = [str(b) for b in bounds if b is not None]
                return f"[{'..'.join(parts)}]" if parts else ""
        return ""

    def _literal(self, e: Element | None) -> Any:
        if e is None:
            return None
        if e["@type"] == "LiteralInfinity":
            return "*"
        if e["@type"].startswith("Literal"):
            return e.get("value")
        if e["@type"] == "FeatureReferenceExpression" and e.get("referent"):
            return self.ref_name(e["referent"])
        return None

    def value_of(self, feature: Element) -> Any:
        for r in self.relationships(feature):
            if r["@type"] == "FeatureValue":
                return self._literal(self.get(r.get("value")))
        return None

    def metadata(self, e: Element) -> list[tuple[str, dict[str, Any]]]:
        """(metadata definition name, {feature: value}) for each metadata applied to e."""
        out = []
        for m in self.members(e):
            if m["@type"] == "MetadataUsage":
                values = {self.name(f): self.value_of(f) for f in self.members(m) if self.name(f)}
                out.append((self.type_label(m), values))
        return out

    def doc(self, e: Element) -> str:
        bodies = [d.get("body", "") for d in (self.get(x) for x in e.get("documentation", [])) if d]
        return " ".join(" ".join(b.split()) for b in bodies if b)

    def keyword(self, e: Element) -> str:
        return str(KEYWORDS.get(e["@type"], e["@type"]))

    @staticmethod
    def is_definition(e: Element) -> bool:
        return str(e["@type"]).endswith("Definition")

    def descendants(self, e: Element) -> list[Element]:
        out: list[Element] = []
        for m in self.members(e):
            out.append(m)
            out += self.descendants(m)
        return out

    # views -----------------------------------------------------------------------------------
    def views(self) -> list[Element]:
        return [
            e for e in self.elements if e["@type"] == "ViewUsage" and not e.get("isLibraryElement")
        ]

    def view(self, name: str) -> Element:
        for v in self.views():
            if name in (self.name(v), v.get("qualifiedName"), self.short(v)):
                return v
        known = ", ".join(self.name(v) for v in self.views())
        raise PrettyViewError(f"no view named {name!r}; the model declares: {known}")

    def view_kind(self, v: Element) -> str:
        for r in self.relationships(v):
            if r["@type"] == "ViewRenderingMembership":
                rendering = self.get(r.get("ownedRendering") or r.get("referencedRendering"))
                name = self.name(rendering) if rendering else ""
                if name in VIEW_KINDS:
                    return VIEW_KINDS[name]
        for t in self.types(v):
            name = self.ref_name(t)
            if name in VIEW_KINDS:
                return VIEW_KINDS[name]
        raise PrettyViewError(
            f"view {self.name(v)}: no rendering or view definition PrettyView draws"
        )

    def exposed(self, v: Element) -> list[Element]:
        """The exposed elements of a view, in model order, after its filter conditions."""
        seen: dict[str, Element] = {}
        conditions = []
        for r in self.relationships(v):
            if r["@type"] in ("MembershipExpose", "NamespaceExpose"):
                if r["@type"] == "MembershipExpose":
                    membership = self.get(r.get("importedMembership"))
                    roots = [self.get(membership.get("memberElement"))] if membership else []
                else:
                    namespace = self.get(r.get("importedNamespace"))
                    roots = list(self.members(namespace)) if namespace else []
                for root in roots:
                    if root is None:
                        continue
                    for e in [root] + (self.descendants(root) if r.get("isRecursive") else []):
                        seen.setdefault(e["@id"], e)
            elif r["@type"] == "ElementFilterMembership":
                condition = self.get(r.get("condition"))
                if condition is not None:
                    conditions.append(condition)
        return [e for e in seen.values() if all(self._holds(c, e) for c in conditions)]

    def _operands(self, expression: Element) -> list[Element]:
        out = []
        for r in self.relationships(expression):
            if r["@type"] == "ParameterMembership":
                feature = self.get(r.get("memberElement"))
                if feature is not None:
                    out.append(feature)
        return out

    def _holds(self, expression: Element, e: Element) -> bool:
        operator = expression.get("operator")
        operands = self._operands(expression)
        values = [
            self.get(r.get("value"))
            for f in operands
            for r in self.relationships(f)
            if r["@type"] == "FeatureValue"
        ]
        if operator in ("or", "|"):
            return any(self._holds(x, e) for x in values if x)
        if operator in ("and", "&"):
            return all(self._holds(x, e) for x in values if x)
        if operator == "not":
            return not all(self._holds(x, e) for x in values if x)
        if operator == "xor":
            return sum(self._holds(x, e) for x in values if x) == 1
        if operator == "@" and operands:
            for t in self.types(operands[0]):
                qualified = self.library_name(t)
                if qualified.startswith("SysML::"):
                    return bool(e["@type"] == qualified.split("::")[-1])
                return any(name == self.ref_name(t) for name, _ in self.metadata(e))
        raise PrettyViewError(
            f"filter operator {operator!r} is not supported; "
            "PrettyView evaluates @, and, or, not, xor"
        )


# ---- text measure (Helvetica metrics; Arial and Liberation Sans share them) -------------------

_REGULAR = (
    "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 "
    "556 556 556 278 278 584 584 584 556 1015 667 667 722 722 667 611 778 722 278 500 667 556 833 "
    "722 778 667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556 333 556 556 500 556 "
    "556 278 556 556 222 222 500 222 833 556 556 556 556 333 500 278 556 500 722 500 500 500 334 "
    "260 334 584"
)
_BOLD = (
    "278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 "
    "556 556 556 333 333 584 584 584 611 975 722 722 722 722 667 611 778 722 278 556 722 611 833 "
    "722 778 667 778 722 667 611 722 667 944 667 667 611 333 278 333 584 556 333 556 611 556 611 "
    "556 333 611 611 278 278 556 278 889 611 611 611 611 389 556 333 611 556 778 556 556 500 389 "
    "280 389 584"
)
WIDTHS = {False: [int(x) for x in _REGULAR.split()], True: [int(x) for x in _BOLD.split()]}


def text_width(text: str, size: float, bold: bool = False) -> float:
    table = WIDTHS[bold]
    units = sum(table[ord(c) - 32] if 32 <= ord(c) <= 126 else 556 for c in text)
    return units / 1000 * size * 1.03  # 3 % margin for hinting and fallback fonts


# ---- style ------------------------------------------------------------------------------------

FONT_STACK = "Helvetica, Arial, 'Liberation Sans', 'Nimbus Sans', sans-serif"
PRESETS = {"single": 252.0, "double": 515.5}  # IEEE column widths, 3.5 in and 7.16 in, in pt
NAME, SMALL, MIN_TEXT = 8.0, 7.0, 7.0
PAD, GAP_X, GAP_Y, MARGIN = 5.0, 34.0, 16.0, 6.0
PIN = 5.0
PIN_STEP = 13.0


@dataclass
class Style:
    dash: bool = False
    fill: bool = False
    keywords: list[str] = field(default_factory=list)
    pills: list[str] = field(default_factory=list)
    data: dict[str, str] = field(default_factory=dict)
    tooltip: list[str] = field(default_factory=list)
    legend: list[int] = field(default_factory=list)


class _Placeholder(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "n"


class _Missing(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return ""


def style_of(model: Model, e: Element, config: dict[str, Any]) -> Style:
    """Apply the config's metadata mappings to one element."""
    style = Style()
    found = model.metadata(e)
    for index, mapping in enumerate(config.get("mappings", [])):
        when = mapping.get("when", {})
        candidates = list(found)
        if when.get("from_type"):
            for t in model.types(e):
                typed = model.get(t)
                if typed is not None:
                    candidates += model.metadata(typed)
        for name, values in candidates:
            if name != when.get("metadata"):
                continue
            if "feature" in when and str(values.get(when["feature"])) != str(when.get("equals")):
                continue
            look = mapping.get("style", {})
            fmt = _Missing({k: "" if v is None else v for k, v in values.items()})
            style.dash |= bool(look.get("dash"))
            style.fill |= bool(look.get("fill"))
            if look.get("keyword"):
                style.keywords.append(str(look["keyword"]))
            if look.get("pill"):
                style.pills.append(str(look["pill"]).format_map(fmt))
            for key, value in look.get("data", {}).items():
                style.data[key] = str(value).format_map(fmt)
            if look.get("tooltip"):
                style.tooltip.append(str(look["tooltip"]).format_map(fmt))
            if mapping.get("legend") and index not in style.legend:
                style.legend.append(index)
            break
    return style


# ---- diagram objects --------------------------------------------------------------------------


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


# ---- building nodes ---------------------------------------------------------------------------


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


PIN_TEXT = 6.5 * 1.08  # pill text: 7 pt once IEEE-scaled figures stay at 100 %
ROW_H = SMALL * 1.45


def _row_width(row: Row) -> float:
    width = text_width(" ".join(f"«{k}»" for k in row.style.keywords) + " " + row.text, SMALL)
    return width + sum(text_width(p, PIN_TEXT) + 10 for p in row.style.pills) + 6


# ---- layered placement ------------------------------------------------------------------------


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


# ---- views ------------------------------------------------------------------------------------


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


def _all_nodes(diagram: Diagram) -> list[Node]:
    return [n for root in diagram.roots for n in root.walk()]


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


# ---- orthogonal routing -----------------------------------------------------------------------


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


# ---- labels -----------------------------------------------------------------------------------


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


# ---- checks -----------------------------------------------------------------------------------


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


# ---- SVG --------------------------------------------------------------------------------------


def _f(v: float) -> str:
    text = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _el(tag: str, attrs: dict[str, Any], text: str | None = None) -> str:
    """One SVG element; numbers are written with at most two decimals."""
    parts = [tag]
    for key, value in attrs.items():
        shown = (
            _f(value) if isinstance(value, float | int) and not isinstance(value, bool) else value
        )
        parts.append(f'{key}="{_esc(str(shown))}"')
    head = "<" + " ".join(parts)
    return head + "/>" if text is None else f"{head}>{_esc(text)}</{tag}>"


CSS = (
    "text{fill:#000}.kw{font-size:7px;font-style:italic}.nm{font-size:8px;font-weight:700}"
    ".rw{font-size:7px}.ct{font-size:7px;font-style:italic}.lb{font-size:7px}"
    ".ttl{font-size:8px;font-weight:700}.pl{font-size:7px}"
    ".bx{fill:#fff;stroke:#000;stroke-width:.75}.bx.light{fill:#e6e6e6}"
    ".bx.dash{stroke-dasharray:3 2}.fr{fill:none;stroke:#000;stroke-width:.75}"
    ".sep{stroke:#000;stroke-width:.5}.ln{fill:none;stroke:#000;stroke-width:.6}"
    ".ln.dash{stroke-dasharray:2 1.5}.pin{fill:#fff;stroke:#000;stroke-width:.6}"
    ".pill{fill:#fff;stroke:#000;stroke-width:.5}.lbg{fill:#fff}"
    ".rowbox{fill:none;stroke:#000;stroke-width:.5;stroke-dasharray:2 1.5}.rowfill{fill:#e6e6e6}"
)
MARKERS = (
    '<defs><marker id="fa" viewBox="0 0 8 6" refX="8" refY="3" markerWidth="8" '
    'markerHeight="6" markerUnits="userSpaceOnUse" orient="auto">'
    '<path d="M0,0 L8,3 L0,6 z"/></marker>'
    '<marker id="oa" viewBox="0 0 8 6" refX="8" refY="3" markerWidth="8" markerHeight="6" '
    'markerUnits="userSpaceOnUse" orient="auto">'
    '<path d="M0,0 L8,3 L0,6" fill="none" stroke="#000" stroke-width=".6"/></marker>'
    '<marker id="ht" viewBox="0 0 10 8" refX="10" refY="4" markerWidth="10" markerHeight="8" '
    'markerUnits="userSpaceOnUse" orient="auto">'
    '<path d="M0,0 L10,4 L0,8 z" fill="#fff" stroke="#000" stroke-width=".6"/></marker>'
    '<marker id="fd" viewBox="0 0 12 6" refX="0" refY="3" markerWidth="12" markerHeight="6" '
    'markerUnits="userSpaceOnUse" orient="auto"><path d="M0,3 L6,0 L12,3 L6,6 z"/></marker></defs>'
)
LINE_MARKERS = {
    "composition": "url(#fd)",
    "typing": "url(#ht)",
    "flow": "url(#fa)",
    "succession": "url(#oa)",
}
NOTATION = {  # edge kind -> legend text
    "composition": "composite part (role name)",
    "typing": "defined by",
    "flow": "item flow, labelled with the item type",
    "succession": "succession (then)",
    "binding": "binding connector (=)",
}


def svg(diagram: Diagram, model: Model, config: dict[str, Any]) -> str:
    ox, oy = MARGIN, MARGIN + 16
    legend = _legend_entries(diagram, config)
    legend_h = 12.0 * len(legend) + (6 if legend else 0)
    legend_w = max([34 + text_width(t, SMALL) for _, t in legend] or [0])
    diagram.width = max(diagram.width, legend_w, text_width(diagram.title, 8, True) + 24)
    width = diagram.width + 2 * MARGIN
    height = diagram.height + 16 + 2 * MARGIN + legend_h
    view = str(diagram.view.get("qualifiedName") or model.name(diagram.view))
    meta = {
        "generator": f"PrettyView {__version__}",
        "validator": model.stamp["validator"],
        "export_sha256": model.stamp["export"]["sha256"],
        "sources": model.stamp["sources"],
        "view": view,
    }
    root = {
        "xmlns": "http://www.w3.org/2000/svg",
        "width": f"{_f(width)}pt",
        "height": f"{_f(height)}pt",
        "viewBox": f"0 0 {_f(width)} {_f(height)}",
        "font-family": FONT_STACK,
        "data-view": view,
        "data-kind": diagram.kind,
    }
    out = [_el("svg", root)[:-2] + ">"]
    out.append(_el("title", {}, diagram.title))
    out.append(_el("metadata", {}, json.dumps(meta, sort_keys=True)))
    out.append(f"<style>{CSS}</style>")
    out.append(MARKERS)
    tab = text_width(diagram.title, 8, True) + 12
    out.append(_el("rect", {"width": "100%", "height": "100%", "fill": "#fff"}))
    out.append('<g class="view-frame">')
    out.append(
        _el("rect", {"class": "fr", "x": 0.5, "y": 0.5, "width": width - 1, "height": height - 1})
    )
    out.append(_el("path", {"class": "fr", "d": f"M.5,14 H{_f(tab)} L{_f(tab + 5)},9 V.5"}))
    out.append(_el("text", {"class": "ttl", "x": 5, "y": 10}, diagram.title))
    out.append("</g>")
    out.append(f'<g transform="translate({_f(ox)},{_f(oy)})">')
    for top in diagram.roots:
        for node in top.walk():
            out.append(_svg_node(node, model))
    for k, edge in enumerate(diagram.edges):
        out.append(_svg_edge(edge, k, model))
    out.append("</g>")
    if legend:
        y = oy + diagram.height + MARGIN + 6
        out.append('<g class="legend">')
        for sample, text in legend:
            out.append(sample.format(x=_f(ox), y=_f(y), y2=_f(y + 4), x2=_f(ox + 20)))
            out.append(_el("text", {"class": "lb", "x": ox + 34, "y": y + 6.5}, text))
            y += 12
        out.append("</g>")
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _legend_entries(diagram: Diagram, config: dict[str, Any]) -> list[tuple[str, str]]:
    """Samples and texts for the mappings drawn in this view and the edge kinds it uses."""
    entries = []
    mappings = config.get("mappings", [])
    for index in diagram.legend:
        look = mappings[index].get("style", {})
        cls = "bx" + (" dash" if look.get("dash") else "") + (" light" if look.get("fill") else "")
        sample = ""
        if look.get("dash") or look.get("fill") or not look.get("pill"):
            sample = f'<rect class="{cls}" x="{{x}}" y="{{y}}" width="20" height="9" rx="2"/>'
        if look.get("pill"):  # the pill as drawn, every {field} shown as "n"
            text = str(look["pill"]).format_map(_Placeholder())
            width = text_width(text, PIN_TEXT) + 6
            pill = _pill(0, 0, width, 9, text).replace("{", "{{").replace("}", "}}")
            sample += f'<g transform="translate({{x}},{{y}})">{pill}</g>'
        entries.append((sample, str(mappings[index]["legend"])))
    kinds = {e.kind for e in diagram.edges}
    for kind, text in NOTATION.items():
        if kind in kinds:
            cls = "ln dash" if kind == "succession" else "ln"
            marker = LINE_MARKERS.get(kind)
            end = "marker-start" if kind == "composition" else "marker-end"
            extra = f' {end}="{marker}"' if marker else ""
            entries.append((f'<path class="{cls}" d="M{{x}},{{y2}} H{{x2}}"{extra}/>', text))
    return entries


def _svg_node(node: Node, model: Model) -> str:
    e = node.element
    attrs = {
        "id": "pv-" + e["@id"],
        "class": "node " + model.keyword(e).replace(" ", "-"),
        "data-element": str(e.get("qualifiedName") or model.name(e)),
    }
    if model.short(e):
        attrs["data-short-name"] = model.short(e)
    for key, value in sorted(node.style.data.items()):
        attrs["data-" + key] = value
    parts = [_el("g", attrs)[:-2] + ">"]
    tip = [x for x in [model.doc(e), *node.style.tooltip] if x.strip()]
    if tip:
        parts.append(_el("title", {}, " — ".join(tip)))
    cls = "bx" + (" dash" if node.style.dash else "") + (" light" if node.style.fill else "")
    box = {"class": cls, "x": node.x, "y": node.y, "width": node.w, "height": node.h}
    parts.append(_el("rect", {**box, "rx": 0 if node.definition else 4}))
    left = bool(node.frame or node.children)
    tx = node.x + PAD if left else node.x + node.w / 2
    anchor = {} if left else {"text-anchor": "middle"}
    y = node.y + PAD + SMALL
    parts.append(_el("text", {"class": "kw", "x": tx, "y": y, **anchor}, node.keyword))
    y += NAME * 1.2
    for line in node.lines:
        parts.append(_el("text", {"class": "nm", "x": tx, "y": y, **anchor}, line))
        y += NAME * 1.25
    px = node.x + node.w - 3
    for pill in node.style.pills:
        pw = text_width(pill, PIN_TEXT) + 6
        parts.append(_pill(px - pw, node.y + 2.5, pw, 9, pill))
        px -= pw + 2
    y = node.y + PAD + SMALL * 1.25 + NAME * 1.25 * len(node.lines) + PAD - 1
    cx = node.x + node.w / 2
    for title, rows in node.compartments:
        parts.append(
            _el("line", {"class": "sep", "x1": node.x, "x2": node.x + node.w, "y1": y, "y2": y})
        )
        y += 4 + SMALL
        parts.append(_el("text", {"class": "ct", "x": cx, "y": y, "text-anchor": "middle"}, title))
        y += SMALL * 0.3
        for row in rows:
            y += ROW_H
            parts += _svg_row(node, row, y)
    for pin in node.pins:
        r = pin.rect()
        parts.append(
            _el("rect", {"class": "pin", "x": r[0], "y": r[1], "width": PIN, "height": PIN})
        )
        lr = _pin_label_rect(pin)
        parts.append(_el("text", {"class": "lb", "x": lr[0], "y": lr[3] - 1.5}, pin.label))
    parts.append("</g>")
    return "".join(parts)


def _pill(x: float, y: float, w: float, h: float, text: str) -> str:
    rect = _el("rect", {"class": "pill", "x": x, "y": y, "width": w, "height": h, "rx": h / 2})
    label = _el(
        "text", {"class": "pl", "x": x + w / 2, "y": y + h - 1.6, "text-anchor": "middle"}, text
    )
    return rect + label


def _svg_row(node: Node, row: Row, y: float) -> list[str]:
    keywords = " ".join(f"«{k}»" for k in row.style.keywords)
    text = (keywords + " " if keywords else "") + row.text
    width = text_width(text, SMALL)
    band = {"x": node.x + PAD - 2, "y": y - SMALL - 1, "width": width + 4, "height": SMALL + 3.5}
    out = []
    if row.style.fill:
        out.append(_el("rect", {"class": "rowfill", **band}))
    if row.style.dash:
        out.append(_el("rect", {"class": "rowbox", **band, "rx": 1.5}))
    out.append(
        _el(
            "text",
            {"class": "rw", "id": "pv-" + row.element["@id"], "x": node.x + PAD, "y": y},
            text,
        )
    )
    x = node.x + PAD + width + 6
    for pill in row.style.pills:
        pw = text_width(pill, PIN_TEXT) + 6
        out.append(_pill(x, y - SMALL, pw, 8.5, pill))
        x += pw + 2
    return out


def _svg_edge(edge: Edge, k: int, model: Model) -> str:
    attrs = {"id": f"pv-edge-{k}", "class": f"edge {edge.kind}"}
    if edge.element is not None:
        name = edge.element.get("qualifiedName") or model.name(edge.element) or edge.element["@id"]
        attrs["data-element"] = str(name)
    line = {
        "class": "ln dash" if edge.kind == "succession" else "ln",
        "d": "M" + " L".join(f"{_f(x)},{_f(y)}" for x, y in edge.points),
    }
    if edge.kind in LINE_MARKERS:
        line["marker-start" if edge.kind == "composition" else "marker-end"] = LINE_MARKERS[
            edge.kind
        ]
    parts = [_el("g", attrs)[:-2] + ">", _el("path", line)]
    if edge.label and edge.label_rect:
        r = edge.label_rect
        box = {"class": "lbg", "x": r[0], "y": r[1], "width": r[2] - r[0], "height": r[3] - r[1]}
        parts.append(_el("rect", box))
        parts.append(_el("text", {"class": "lb", "x": r[0] + 2, "y": r[3] - 2.2}, edge.label))
    parts.append("</g>")
    return "".join(parts)


# ---- command line -----------------------------------------------------------------------------


def render(model: Model, view_name: str, config: dict[str, Any]) -> tuple[str, Diagram]:
    diagram = build(model, model.view(view_name), config)
    return svg(diagram, model, config), diagram


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="prettyview", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    st = sub.add_parser("stamp", help="bind an export to its validator and sources")
    st.add_argument("--export", type=Path, required=True)
    st.add_argument(
        "--library", type=Path, required=True, help="the validator's library-references file"
    )
    st.add_argument("--validator", required=True, help="validator name, e.g. OpenSysML")
    st.add_argument("--validator-version", required=True)
    st.add_argument("sources", nargs="+", type=Path)
    st.add_argument("-o", "--output", type=Path, required=True)
    rd = sub.add_parser("render", help="draw views of a stamped export as SVG")
    rd.add_argument("export", type=Path)
    rd.add_argument("--stamp", type=Path)
    rd.add_argument("--config", type=Path)
    which = rd.add_mutually_exclusive_group(required=True)
    which.add_argument("--view")
    which.add_argument("--all", action="store_true")
    rd.add_argument(
        "-o", "--output", type=Path, help="SVG file (with --view) or directory (with --all)"
    )
    rd.add_argument("--preset", choices=sorted(PRESETS), default=None)
    rd.add_argument("--check", action="store_true", help="fail on overlaps, crossings or size")
    args = parser.parse_args(argv)
    try:
        if args.command == "stamp":
            record = make_stamp(
                args.export, args.library, args.sources, args.validator, args.validator_version
            )
            args.output.write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            return 0
        model = load(args.export, args.stamp)
        config = _read_json(args.config) if args.config else {}
        preset = args.preset or config.get("preset")
        names = [model.name(v) for v in model.views()] if args.all else [args.view]
        failed = False
        for name in names:
            text, diagram = render(model, name, config)
            if args.output:
                target = args.output / f"{name}.svg" if args.all else args.output
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
            elif not args.check:
                sys.stdout.write(text)
            if args.check:
                problems = check(diagram, preset)
                for problem in problems:
                    print(f"{name}: {problem}", file=sys.stderr)
                failed |= bool(problems)
                if not problems:
                    print(f"{name}: ok ({diagram.width + 2 * MARGIN:.0f} pt wide)", file=sys.stderr)
        return 1 if failed else 0
    except PrettyViewError as error:
        print(f"prettyview: {error}", file=sys.stderr)
        return 2
