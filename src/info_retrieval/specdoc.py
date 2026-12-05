"""Parse a 3GPP specification into clauses with canonical addresses, and compare two parses.

A clause is one heading and the body directly under it, up to the next heading.
Its address is ``<spec>@<version>#<clause>``, for example ``24.501@15.7.0#5.5.1.2.4``.
Two parsers produce the same record: ``parse`` reads a ``.docx`` (``parser: docx``) and
``parse_markdown`` reads the Markdown rendering of the GSMA/3GPP mirror (``parser: gsma_md``).
"""

import hashlib
import html
import re
import statistics
from pathlib import Path
from typing import IO, Any

from docx import Document
from docx.table import Table

Clause = dict[str, Any]

ANNEX = re.compile(r"^Annex\s+([A-Z]+)\b[\s:(]*(.*)$", re.DOTALL)
NUMBERED = re.compile(r"^(?:\d+[A-Za-z]*|[A-Z])(?:\.\d+[A-Za-z]*)*$")
MD_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
MD_SEPARATOR = re.compile(r"^\|?(\s*:?-+:?\s*\|)+\s*:?-*:?\s*$")
MD_MARKUP = re.compile(r"<[^>]+>|\*\*|__|!\[[^\]]*\]\([^)]*\)")
MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|<>])")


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


def _cells_line(cells: list[str]) -> str:
    kept: list[str] = []
    for value in cells:
        if not kept or value != kept[-1]:  # merged cells repeat their text
            kept.append(value)
    return "| " + " | ".join(kept) + " |"


def _table_text(table: Table) -> str:
    return "\n".join(
        _cells_line([" ".join(cell.text.split()) for cell in row.cells]) for row in table.rows
    )


def _path(number: str, titles: dict[str, str]) -> list[str]:
    parts = number.split(".")
    prefixes = [".".join(parts[:i]) for i in range(1, len(parts) + 1)]
    return [titles[p] for p in prefixes if p in titles]


class _Builder:
    """Collects clauses in document order; both parsers feed it headings and body blocks."""

    def __init__(self, spec: str, version: str, parser: str) -> None:
        self.spec, self.version, self.parser = spec, version, parser
        self.clauses: list[Clause] = []
        self.titles: dict[str, str] = {}
        self.seen: dict[str, int] = {}

    def heading(self, number: str, title: str) -> None:
        self.titles.setdefault(number, title)
        self.seen[number] = self.seen.get(number, 0) + 1
        clause = number if self.seen[number] == 1 else f"{number}~{self.seen[number]}"
        self.clauses.append(
            {
                "_id": f"{self.spec}@{self.version}#{clause}",
                "spec": self.spec,
                "version": self.version,
                "release": int(self.version.split(".")[0]),
                "clause": clause,
                "title": title,
                "path": _path(number, self.titles),
                "parser": self.parser,
                "tables": 0,
                "body": [],
            }
        )

    def body(self, text: str, table: bool = False) -> None:
        if self.clauses and text:
            self.clauses[-1]["body"].append(text)
            self.clauses[-1]["tables"] += int(table)

    def done(self) -> list[Clause]:
        for record in self.clauses:
            record["text"] = "\n".join(record.pop("body"))
        return self.clauses


def parse(source: Path | IO[bytes], spec: str, version: str) -> list[Clause]:
    """Clauses of a ``.docx``: a heading is a paragraph whose style starts with ``Heading``."""
    out = _Builder(spec, version, "docx")
    document = Document(str(source) if isinstance(source, Path) else source)
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            out.body(_table_text(block), table=True)
            continue
        style = block.style.name if block.style is not None else ""
        if style.startswith("Heading") and block.text.strip():
            out.heading(*_split_heading(block.text))
        else:
            out.body(block.text.strip())
    return out.done()


def _md_text(text: str) -> str:
    """Plain text of one Markdown line or cell: tags, emphasis, images and escapes removed."""
    text = MD_ESCAPE.sub(r"\1", MD_MARKUP.sub("", re.sub(r"<br\s*/?>", " ", text)))
    return html.unescape(text).strip()


def _md_row(line: str) -> str | None:
    """One table row as ``| cell | cell |``; None for separator and all-empty rows."""
    if MD_SEPARATOR.match(line.strip()):
        return None
    cells = [" ".join(_md_text(cell).split()) for cell in line.strip().strip("|").split("|")]
    return _cells_line(cells) if any(cells) else None


def _md_heading(text: str) -> tuple[str, str]:
    """(clause number, title): a leading clause number, else as for a ``.docx`` heading."""
    text = " ".join(_md_text(text).split())
    number, _, title = text.partition(" ")
    return (number, title) if NUMBERED.match(number) else _split_heading(text)


def parse_markdown(text: str, spec: str, version: str) -> list[Clause]:
    """Clauses of a GSMA/3GPP ``raw.md``: ``#`` headings, pipe tables, paragraphs."""
    out = _Builder(spec, version, "gsma_md")
    rows: list[str] = []
    for line in [*text.splitlines(), ""]:
        if line.lstrip().startswith("|"):
            row = _md_row(line)
            rows += [row] if row else []
            continue
        if rows:  # a table ends at the first line that is not a row
            out.body("\n".join(rows), table=True)
            rows = []
        heading = MD_HEADING.match(line)
        if heading and _md_text(heading.group(2)):
            out.heading(*_md_heading(heading.group(2)))
        elif line.strip() not in {"---", "***"}:
            out.body(_md_text(line))
    return out.done()


def _clause_key(clause: str) -> list[Any]:
    """Document order of clause numbers: 5.10 after 5.9, annexes after numbers."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", clause)]


def _norm(title: str) -> str:
    return " ".join(title.split()).casefold()


def _capped(values: set[str], cap: int) -> dict[str, Any]:
    return {"total": len(values), "first": sorted(values, key=_clause_key)[:cap]}


def _distribution(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values)
    twentieths = statistics.quantiles(ordered, n=20, method="inclusive") if len(ordered) > 1 else []
    return {
        "min": round(ordered[0], 4),
        "p5": round(twentieths[0] if twentieths else ordered[0], 4),
        "median": round(statistics.median(ordered), 4),
        "p95": round(twentieths[-1] if twentieths else ordered[0], 4),
        "max": round(ordered[-1], 4),
    }


def compare(
    ours: list[Clause], theirs: list[Clause], band: tuple[float, float], cap: int = 50
) -> dict[str, Any]:
    """Compare two parses of one document, matching clauses by number."""
    mine = {c["clause"]: c for c in ours}
    other = {c["clause"]: c for c in theirs}
    numbered_mine = {n for n in mine if NUMBERED.match(n.split("~")[0])}
    numbered_other = {n for n in other if NUMBERED.match(n.split("~")[0])}
    matched = sorted(numbered_mine & numbered_other, key=_clause_key)
    titles = [
        {"clause": n, "ours": mine[n]["title"], "theirs": other[n]["title"]}
        for n in matched
        if _norm(mine[n]["title"]) != _norm(other[n]["title"])
    ]
    ratios: list[float] = []
    within = one_side_empty = both_empty = 0
    for n in matched:
        a, b = len(mine[n]["text"]), len(other[n]["text"])
        if a == b == 0:
            both_empty += 1
            within += 1
        elif a == 0 or b == 0:
            one_side_empty += 1
        else:
            ratios.append(a / b)
            within += band[0] <= a / b <= band[1]
    return {
        "clauses": {"ours": len(ours), "theirs": len(theirs)},
        "numbered": {"ours": len(numbered_mine), "theirs": len(numbered_other)},
        "unnumbered": {
            "ours": _capped(set(mine) - numbered_mine, cap),
            "theirs": _capped(set(other) - numbered_other, cap),
        },
        "matched": len(matched),
        "matched_share_of_ours": round(len(matched) / max(len(numbered_mine), 1), 4),
        "matched_share_of_theirs": round(len(matched) / max(len(numbered_other), 1), 4),
        "only_ours": _capped(numbered_mine - numbered_other, cap),
        "only_theirs": _capped(numbered_other - numbered_mine, cap),
        "title_mismatches": {"total": len(titles), "first": titles[:cap]},
        "length_ratio": {
            "band": list(band),
            "distribution": _distribution(ratios),
            "both_empty": both_empty,
            "one_side_empty": one_side_empty,
            "outside_band": len(matched) - within,
            "within_share": round(within / max(len(matched), 1), 4),
        },
        "tables": {
            "ours": sum(c["tables"] for c in ours),
            "theirs": sum(c["tables"] for c in theirs),
            "matched_clauses_with_different_count": sum(
                1 for n in matched if mine[n]["tables"] != other[n]["tables"]
            ),
        },
    }


def sample(pairs: list[tuple[Clause, Clause]], size: int, chars: int) -> list[dict[str, Any]]:
    """``size`` matched clause pairs with the lowest sha256 of ``_id``, texts truncated."""
    chosen = sorted(pairs, key=lambda p: hashlib.sha256(p[0]["_id"].encode()).hexdigest())
    return [
        {
            "_id": a["_id"],
            "title": {"ours": a["title"], "theirs": b["title"]},
            "length": {"ours": len(a["text"]), "theirs": len(b["text"])},
            "ours": a["text"][:chars],
            "theirs": b["text"][:chars],
        }
        for a, b in chosen[:size]
    ]
