"""The model as the validator's export states it: names, types, values, metadata, views."""

from __future__ import annotations

import re
from typing import Any

from prettyview.common import Element, PrettyViewError

HASH = re.compile(r"[0-9a-f]{16,64}")  # a commit or content hash, shown git-style when asked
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

    def _literal(self, e: Element | None, depth: int = 0) -> Any:
        if e is None:
            return None
        if e["@type"] == "LiteralInfinity":
            return "*"
        if e["@type"].startswith("Literal"):
            return e.get("value")
        if e["@type"] == "FeatureReferenceExpression" and e.get("referent"):
            referent = self.get(e["referent"])  # an attribute with a value stands for the value
            if referent is not None and depth < 8:
                for r in self.relationships(referent):
                    if r["@type"] == "FeatureValue":
                        return self._literal(self.get(r.get("value")), depth + 1)
            return self.ref_name(e["referent"])
        return None

    def value_text(
        self, feature: Element, max_chars: int = 0, short_hashes: bool = False
    ) -> str | None:
        """The value of a feature as written in a compartment: strings quoted, long ones cut."""
        for r in self.relationships(feature):
            if r["@type"] == "FeatureValue":
                value = self._literal(self.get(r.get("value")))
                if value is None:
                    return None
                if isinstance(value, bool):
                    return str(value).lower()
                if isinstance(value, str) and self._is_string(self.get(r.get("value"))):
                    if short_hashes and HASH.fullmatch(value):
                        value = value[:7] + "\u2026"
                    if max_chars and len(value) > max_chars:
                        value = value[: max_chars - 1] + "\u2026"
                    return '"' + value + '"'
                return str(value)
        return None

    def _is_string(self, e: Element | None, depth: int = 0) -> bool:
        if e is None or depth > 8:
            return False
        if e["@type"] == "LiteralString":
            return True
        if e["@type"] == "FeatureReferenceExpression":
            referent = self.get(e.get("referent"))
            for r in self.relationships(referent) if referent else []:
                if r["@type"] == "FeatureValue":
                    return self._is_string(self.get(r.get("value")), depth + 1)
        return False

    def expression_text(self, e: Element | None, depth: int = 0) -> str:
        """An expression as SysML text: literals, feature references and chains, and operator
        expressions (unary and binary, nested ones in parentheses). Anything else is refused
        rather than drawn wrongly."""
        if e is None or depth > 12:
            raise PrettyViewError("an expression PrettyView cannot read")
        kind = e["@type"]
        if kind == "LiteralString":
            return '"' + str(e.get("value", "")) + '"'
        if kind == "LiteralBoolean":
            return "true" if e.get("value") else "false"
        if kind == "LiteralInfinity":
            return "*"
        if kind.startswith("Literal"):
            return str(e.get("value"))
        if kind == "FeatureReferenceExpression":
            return self.ref_name(e.get("referent"))
        if kind == "FeatureChainExpression":
            parts = [self.expression_text(v, depth + 1) for v in self._operand_values(e)]
            target = self.ref_name(e.get("targetFeature")) if e.get("targetFeature") else ""
            return ".".join([*parts, target] if target else parts)
        if kind == "OperatorExpression":
            operator = str(e.get("operator"))
            values = self._operand_values(e)
            mine = _precedence(operator, len(values))
            args = []
            for v in values:
                text = self.expression_text(v, depth + 1)
                if v and v["@type"] == "OperatorExpression":
                    theirs = _precedence(str(v.get("operator")), len(self._operand_values(v)))
                    if theirs < mine or (theirs == mine and v.get("operator") != operator):
                        text = f"({text})"
                args.append(text)
            if len(args) == 1:
                return f"{operator} {args[0]}" if operator.isalpha() else f"{operator}{args[0]}"
            return f" {operator} ".join(args)
        raise PrettyViewError(f"expressions of kind {kind} are not supported in labels")

    def _operand_values(self, expression: Element) -> list[Element | None]:
        return [
            self.get(r.get("value"))
            for f in self._operands(expression)
            for r in self.relationships(f)
            if r["@type"] == "FeatureValue"
        ]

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


_BINARY = [  # SysML v2 operator precedence, lowest first
    ("??",),
    ("implies",),
    ("or", "|"),
    ("xor",),
    ("and", "&"),
    ("==", "!=", "===", "!=="),
    ("<", ">", "<=", ">="),
    ("..",),
    ("+", "-"),
    ("*", "/", "%"),
    ("^", "**"),
]


def _precedence(operator: str, arity: int) -> float:
    if arity == 1:
        return 4.5 if operator == "not" else len(_BINARY)  # `not` binds tighter than `and`
    for level, operators in enumerate(_BINARY):
        if operator in operators:
            return level
    return len(_BINARY)
