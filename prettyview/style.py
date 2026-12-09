"""Declarative metadata mappings from the config: how an element is drawn."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from prettyview.common import Element
from prettyview.model import Model


@dataclass
class Style:
    dash: bool = False
    fill: bool = False
    keywords: list[str] = field(default_factory=list)
    pills: list[str] = field(default_factory=list)
    data: dict[str, str] = field(default_factory=dict)
    tooltip: list[str] = field(default_factory=list)
    legend: list[int] = field(default_factory=list)
    family: str = ""  # set by a mapping; else the element kind decides (theme.FAMILY_OF)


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
        if "typed_by" in when:  # by the definition: the element's own name or its types'
            names = when["typed_by"] if isinstance(when["typed_by"], list) else [when["typed_by"]]
            own = [model.name(e)] + [model.ref_name(t) for t in model.types(e)]
            if any(n in names for n in own):
                _apply(style, mapping, index, {})
            continue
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
            _apply(style, mapping, index, values)
            break
    return style


def _apply(style: Style, mapping: dict[str, Any], index: int, values: dict[str, Any]) -> None:
    look = mapping.get("style", {})
    fmt = _Missing({k: "" if v is None else v for k, v in values.items()})
    style.dash |= bool(look.get("dash"))
    style.fill |= bool(look.get("fill"))
    if look.get("family"):
        style.family = str(look["family"])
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
