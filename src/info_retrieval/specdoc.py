"""Parse a 3GPP specification (.docx) into clauses with canonical addresses.

A clause is one heading and the body directly under it, up to the next heading.
Its address is ``<spec>@<version>#<clause>``, for example ``24.501@15.7.0#5.5.1.2.4``.
"""

import re
from pathlib import Path
from typing import IO, Any

from docx import Document
from docx.table import Table

ANNEX = re.compile(r"^Annex\s+([A-Z]+)\b[\s:(]*(.*)$", re.DOTALL)


def _split_heading(text: str) -> tuple[str, str]:
    """Return (clause number, title). Unnumbered headings get a slug of their title."""
    text = text.strip()
    if "\t" in text:
        number, title = text.split("\t", 1)
        return number.strip(), " ".join(title.split())
    annex = ANNEX.match(text)
    if annex:
        return annex.group(1), " ".join(text.split())
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "untitled", " ".join(text.split())


def _table_text(table: Table) -> str:
    lines = []
    for row in table.rows:
        cells: list[str] = []
        for cell in row.cells:
            value = " ".join(cell.text.split())
            if not cells or value != cells[-1]:  # merged cells repeat their text
                cells.append(value)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _path(number: str, titles: dict[str, str]) -> list[str]:
    parts = number.split(".")
    prefixes = [".".join(parts[:i]) for i in range(1, len(parts) + 1)]
    return [titles[p] for p in prefixes if p in titles]


def parse(source: Path | IO[bytes], spec: str, version: str) -> list[dict[str, Any]]:
    clauses: list[dict[str, Any]] = []
    titles: dict[str, str] = {}
    seen: dict[str, int] = {}
    current: dict[str, Any] | None = None
    document = Document(str(source) if isinstance(source, Path) else source)
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            if current is not None:
                current["body"].append(_table_text(block))
                current["tables"] += 1
            continue
        style = block.style.name if block.style is not None else ""
        if style.startswith("Heading") and block.text.strip():
            number, title = _split_heading(block.text)
            titles.setdefault(number, title)
            seen[number] = seen.get(number, 0) + 1
            clause = number if seen[number] == 1 else f"{number}~{seen[number]}"
            current = {
                "_id": f"{spec}@{version}#{clause}",
                "spec": spec,
                "version": version,
                "release": int(version.split(".")[0]),
                "clause": clause,
                "title": title,
                "path": _path(number, titles),
                "tables": 0,
                "body": [],
            }
            clauses.append(current)
        elif current is not None and block.text.strip():
            current["body"].append(block.text.strip())
    for clause_record in clauses:
        clause_record["text"] = "\n".join(clause_record.pop("body"))
    return clauses
