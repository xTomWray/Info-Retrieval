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
from collections import Counter
from pathlib import Path
from typing import IO, Any

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

Clause = dict[str, Any]

ANNEX = re.compile(r"^Annex\s+([A-Z]+)\b[\s:(]*(.*)$", re.DOTALL)
# A clause number: digits or one capital (annex), then dot-separated parts such as 2A or 5B1.
NUMBERED = re.compile(r"^(?:\d+|[A-Z])(?:\.\d+[A-Za-z0-9]*)*$")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
HEADING_3GPP = re.compile(r"H\d")
CAPTION_WORDS = {"Table", "Figure", "NOTE"}
DEEP = re.compile(r"^\d+(?:\.\d+[A-Za-z0-9]*){5,}\s")  # used by audit only
MD_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
MD_SEPARATOR = re.compile(r"^\|?(\s*:?-+:?\s*\|)+\s*:?-*:?\s*$")
MD_MARKUP = re.compile(r"<[^>]+>|\*\*|__|!\[[^\]]*\]\([^)]*\)")
MD_RULE = re.compile(r"^-{3,}\s*")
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


# Paragraph children whose runs are visible text. python-docx's paragraph.text reads only
# w:r and w:hyperlink, and so drops e.g. "APN" held in a w:smartTag in 24.301 headings.
TEXT_CONTAINERS = {"hyperlink", "smartTag", "sdt", "sdtContent", "ins", "fldSimple", "customXml"}


def _text(element: Any) -> str:
    """Visible text of a paragraph (or container): its runs, including runs inside smart tags,
    content controls, simple fields, hyperlinks and tracked insertions; deletions excluded."""
    parts = []
    for child in element:
        tag = child.tag.removeprefix(W)
        if tag == "r":
            parts.append(child.text)
        elif tag in TEXT_CONTAINERS:
            parts.append(_text(child))
    return "".join(parts)


def _cell_text(cell: Any) -> str:
    return " ".join("\n".join(_text(p._p) for p in cell.paragraphs).split())


def _table_text(table: Table) -> str:
    return "\n".join(_cells_line([_cell_text(cell) for cell in row.cells]) for row in table.rows)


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


def _is_heading(style: str) -> bool:
    """Word's ``Heading n`` styles and 3GPP's own ``Hn`` styles (``H6`` has no outline level)."""
    return style.startswith("Heading") or HEADING_3GPP.fullmatch(style) is not None


def parse(source: Path | IO[bytes], spec: str, version: str) -> list[Clause]:
    """Clauses of a ``.docx``: a heading is a paragraph whose style starts with ``Heading``."""
    out = _Builder(spec, version, "docx")
    document = Document(str(source) if isinstance(source, Path) else source)
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            out.body(_table_text(block), table=True)
            continue
        style = block.style.name if block.style is not None else ""
        text = _text(block._p)
        if _is_heading(style) and text.strip():
            out.heading(*_split_heading(text))
        else:
            out.body(text.strip())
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
    text = MD_RULE.sub("", " ".join(_md_text(text).split()))  # some headings start with "--- "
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


def _placed(
    numbers: set[str], side: list[Clause], other: list[Clause], matched: set[str], cap: int
) -> dict[str, Any]:
    """Unmatched clauses of ``side`` with where they would sit in ``other``: the matched clause
    before them (``after``), the next clause ``other`` has there, and which clause of ``other``
    holds the text "<number> <title>" in its body, if any (a heading read as body text)."""
    order = [c["clause"] for c in side]
    other_order = [c["clause"] for c in other]
    rows = []
    for number in sorted(numbers, key=_clause_key)[:cap]:
        clause = side[order.index(number)]
        before = [n for n in order[: order.index(number)] if n in matched]
        after = before[-1] if before else None
        start = other_order.index(after) if after else -1
        stretch = other[max(start, 0) : start + 1] if after else []
        for record in other[start + 1 :]:
            if record["clause"] in matched:
                break
            stretch.append(record)
        nxt = other[start + 1] if start + 1 < len(other) else None
        needle = _norm(f"{number} {clause['title']}")
        holder = next((r["clause"] for r in stretch if needle in _norm(r["text"])), None)
        rows.append(
            {
                "clause": number,
                "title": clause["title"],
                "after": after,
                "other_next": {"clause": nxt["clause"], "title": nxt["title"]} if nxt else None,
                "heading_in_other_text": holder,
            }
        )
    return {"total": len(numbers), "first": rows}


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
        "only_ours": _placed(numbered_mine - numbered_other, ours, theirs, set(matched), cap),
        "only_theirs": _placed(numbered_other - numbered_mine, theirs, ours, set(matched), cap),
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


def _outline(paragraph: Any) -> int | None:
    """Outline level of a paragraph: its own ``w:outlineLvl``, else its style chain's."""
    levels = paragraph._p.xpath("./w:pPr/w:outlineLvl/@w:val")
    style = paragraph.style
    while not levels and style is not None:
        levels = style.element.xpath("./w:pPr/w:outlineLvl/@w:val")
        style = style.base_style
    return int(levels[0]) if levels else None


def _style(element: Any, document: Any) -> str:
    style = Paragraph(element, document._body).style
    return style.name if style is not None else ""


def _neighbour(blocks: list[Any], document: Any) -> str:
    """Style and first word (Table, Figure, NOTE or text) of the first non-empty block."""
    for block in blocks:
        if block.tag == f"{W}tbl":
            return "table"
        text = _text(block).strip() if block.tag == f"{W}p" else ""
        if text:
            word = text.split()[0].rstrip(":")
            return f"{_style(block, document)} / {word if word in CAPTION_WORDS else 'text'}"
    return "none"


def _table_audit(document: Any) -> dict[str, Any]:
    """Caption neighbours of each top-level table, spans, nesting and cell paragraph styles."""
    blocks = list(document.element.body)
    neighbours: Counter[str] = Counter()
    first_row: Counter[str] = Counter()
    other_rows: Counter[str] = Counter()
    for i, block in enumerate(blocks):
        if block.tag != f"{W}tbl":
            continue
        before = _neighbour(blocks[max(0, i - 3) : i][::-1], document)
        neighbours[f"{before} || {_neighbour(blocks[i + 1 : i + 4], document)}"] += 1
        for r, row in enumerate(block.findall(f"{W}tr")):
            for p in row.iter(f"{W}p"):
                (first_row if r == 0 else other_rows)[_style(p, document)] += 1
    body = document.element.body
    return {
        "top_level": sum(1 for b in blocks if b.tag == f"{W}tbl"),
        "nested": len(body.xpath(".//w:tbl//w:tbl")),
        "grid_span": len(body.xpath(".//w:tc/w:tcPr/w:gridSpan[@w:val > 1]")),
        "v_merge_restart": len(body.xpath(".//w:tcPr/w:vMerge[@w:val='restart']")),
        "v_merge_continue": len(body.xpath(".//w:tcPr/w:vMerge[not(@w:val) or @w:val='continue']")),
        "header_rows_marked": len(body.xpath(".//w:trPr/w:tblHeader")),
        "caption_neighbours": dict(neighbours.most_common(25)),
        "first_row_styles": dict(first_row),
        "other_row_styles": dict(other_rows.most_common(15)),
    }


def audit(source: Path | IO[bytes]) -> dict[str, Any]:
    """Facts about a ``.docx`` that bear on parsing: paragraph styles (with outline level),
    styles of paragraphs that start with a clause number of depth 6 or more, text that
    ``parse`` leaves out (outside runs and ``TEXT_CONTAINERS``) by the element holding it,
    in body paragraphs and in table cells, and the shape of tables and their captions."""
    document = Document(str(source) if isinstance(source, Path) else source)
    styles: Counter[str] = Counter()
    deep: Counter[str] = Counter()
    skipped: Counter[str] = Counter()
    for element in document.element.body.iter(f"{W}p"):
        paragraph = Paragraph(element, document._body)
        full = "".join(t.text or "" for t in element.iter(f"{W}t"))
        if not full.strip():
            continue
        name = paragraph.style.name if paragraph.style is not None else ""
        in_table = next(element.iterancestors(f"{W}tc"), None) is not None
        if not in_table:
            label = f"{name} (outline {_outline(paragraph)})"
            styles[label] += 1
            if DEEP.match(_text(element)):
                deep[label] += 1
        for child in element:
            tag = child.tag.removeprefix(W)
            if (
                tag not in {"r", "pPr", *TEXT_CONTAINERS}
                and next(child.iter(f"{W}t"), None) is not None
            ):
                where = " in table" if in_table else " in heading" if _is_heading(name) else ""
                skipped[tag + where] += 1
    return {
        "styles": dict(styles),
        "deep_numbered_styles": dict(deep),
        "skipped_text": dict(skipped),
        "tables": _table_audit(document),
    }
