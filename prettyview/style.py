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
