"""Parse a 3GPP specification into clauses with canonical addresses, and compare two parses.

A clause is one heading and the body directly under it, up to the next heading.
Its address is ``<spec>@<version>#<clause>``, for example ``24.501@15.7.0#5.5.1.2.4``.
Two parsers produce the same record: ``parse`` reads a ``.docx`` (``parser: docx``) and
``parse_markdown`` reads the Markdown rendering of the GSMA/3GPP mirror (``parser: gsma_md``).
"""

import hashlib
import html
import io
import re
import statistics
from collections import Counter
from pathlib import Path
from typing import IO, Any, NamedTuple

from docx import Document
from docx.text.paragraph import Paragraph

from info_retrieval import tables
from info_retrieval.tables import TEXT_CONTAINERS, W
from info_retrieval.tables import text_of as _text

Clause = dict[str, Any]


class Parsed(NamedTuple):
    """One parsed document: clauses, table records, and Table captions bound to no table."""

    clauses: list[Clause]
    tables: list[dict[str, Any]]
    unbound_captions: list[dict[str, Any]]


ANNEX = re.compile(r"^Annex\s+([A-Z]+)\b[\s:(]*(.*)$", re.DOTALL)
# A clause number: digits or one capital (annex), then dot-separated parts such as 2A or 5B1.
NUMBERED = re.compile(r"^(?:\d+|[A-Z])(?:\.\d+[A-Za-z0-9]*)*$")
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


def _path(number: str, titles: dict[str, str]) -> list[str]:
    parts = number.split(".")
    prefixes = [".".join(parts[:i]) for i in range(1, len(parts) + 1)]
    return [titles[p] for p in prefixes if p in titles]


class _Builder:
    """Collects clauses in document order; both parsers feed it headings, body text and tables.
    ``key`` names the locator unit: ``block`` (.docx body blocks) or ``line`` (raw.md lines)."""

    def __init__(self, spec: str, version: str, parser: str, source: dict[str, str], key: str):
        self.spec, self.version, self.parser, self.source, self.key = (
            spec,
            version,
            parser,
            source,
            key,
        )
        self.clauses: list[Clause] = []
        self.titles: dict[str, str] = {}
        self.seen: dict[str, int] = {}

    def current(self) -> str:
        return self.clauses[-1]["_id"] if self.clauses else f"{self.spec}@{self.version}#preamble"

    def heading(self, number: str, title: str, locator: dict[str, Any]) -> None:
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
                "source": self.source,
                "locator": locator,
                "tables": 0,
                "table_ids": [],
                "body": [],
            }
        )

    def body(self, text: str) -> None:
        if self.clauses and text:
            self.clauses[-1]["body"].append(text)

    def table(self, records: list[dict[str, Any]]) -> None:
        """A table in place: each record's ``[<_id>]`` line and rendered text."""
        if self.clauses:
            self.clauses[-1]["tables"] += 1
            for record in records:
                self.clauses[-1]["table_ids"].append(record["_id"])
                self.body(f"[{record['_id']}]\n{tables.render(record)}")

    def done(self, last: int) -> list[Clause]:
        starts = [c["locator"][self.key] for c in self.clauses] + [last + 1]
        for record, end in zip(self.clauses, starts[1:], strict=True):
            record["text"] = "\n".join(record.pop("body"))
            record["locator"][f"{self.key}s"] = [record["locator"][self.key], end - 1]
        return self.clauses


class _Tables:
    """Addresses table records: ``#table:<label>`` / ``#figure:<label>`` (``~n`` if repeated),
    else ``<clause address>/table~<n>`` in document order within the clause."""

    def __init__(self, spec: str, version: str) -> None:
        self.prefix = f"{spec}@{version}"
        self.labels: Counter[str] = Counter()
        self.uncaptioned: Counter[str] = Counter()

    def address(
        self, clause: str, found: tuple[str, str, str] | None
    ) -> tuple[str, dict[str, Any]]:
        if found is None:
            self.uncaptioned[clause] += 1
            fields = {"kind": "uncaptioned", "label": None, "title": ""}
            return f"{clause}/table~{self.uncaptioned[clause]}", fields
        kind, label, title = found
        self.labels[f"{kind}:{label}"] += 1
        n = self.labels[f"{kind}:{label}"]
        address = f"{self.prefix}#{kind}:{label}" + (f"~{n}" if n > 1 else "")
        return address, {"kind": kind, "label": label, "title": title}


def _is_heading(style: str) -> bool:
    """Word's ``Heading n`` styles and 3GPP's own ``Hn`` styles (``H6`` has no outline level)."""
    return style.startswith("Heading") or HEADING_3GPP.fullmatch(style) is not None


def _bookmarks(paragraph: Any) -> list[str]:
    return [str(n) for n in paragraph.xpath("./w:bookmarkStart/@w:name")]


def parse(source: Path | IO[bytes], spec: str, version: str, file: str = "") -> Parsed:
    """Clauses and tables of a ``.docx``. A heading is a paragraph in a ``Heading n`` or ``Hn``
    style. Locators count the body's paragraphs and tables together (``block``)."""
    data = source.read_bytes() if isinstance(source, Path) else source.read()
    document = Document(io.BytesIO(data))
    body = document.element.body
    blocks = [b for b in body if b.tag in {f"{W}p", f"{W}tbl"}]
    index = {t: i for i, t in enumerate(body.iter(f"{W}tbl"))}
    texts = [("tbl", "") if b.tag == f"{W}tbl" else ("p", _text(b)) for b in blocks]
    bound = tables.bind(texts)
    captions = set(bound.values())
    src = {"file": file, "sha256": tables.sha256(data)}
    out = _Builder(spec, version, "docx", src, "block")
    names = _Tables(spec, version)
    records: list[dict[str, Any]] = []
    unbound = []
    for i, block in enumerate(blocks):
        clause = out.current()
        if block.tag == f"{W}tbl":
            found = tables.caption(texts[bound[i]][1]) if i in bound else None
            address, fields = names.address(clause, found)
            base = {
                "spec": spec,
                "version": version,
                "release": int(version.split(".")[0]),
                "clause": clause,
                **fields,
                "parent": None,
                "parser": "docx",
                "source": src,
                "locator": {
                    "block": i,
                    "table_index": index[block],
                    "caption_block": bound.get(i),
                    "clause": clause,
                },
            }
            found_records = tables.from_docx(block, address, base, index)
            records += found_records
            out.table(found_records)
            continue
        text = texts[i][1]
        if i in captions:
            continue
        if (found := tables.caption(text)) and found[0] == "table":
            unbound.append({"label": found[1], "block": i, "clause": clause})
        style = Paragraph(block, document._body).style
        if _is_heading(style.name if style is not None else "") and text.strip():
            out.heading(*_split_heading(text), {"block": i, "bookmarks": _bookmarks(block)})
        else:
            out.body(text.strip())
    return Parsed(out.done(len(blocks) - 1), records, unbound)


def table_elements(source: Path | IO[bytes]) -> list[Any]:
    """Every ``w:tbl`` of a .docx in document order, nested ones included (``table_index``)."""
    data = source.read_bytes() if isinstance(source, Path) else source.read()
    return list(Document(io.BytesIO(data)).element.body.iter(f"{W}tbl"))


def read_cells(source: Path | IO[bytes], cells: list[tuple[int, int, int]]) -> list[str]:
    """Texts of cells given as (table_index, row, col) grid coordinates of a .docx, read from
    the file alone (the locator round trip)."""
    found = table_elements(source)
    texts = []
    for table_index, row, col in cells:
        grid = tables._cells(found[table_index])[0]
        tc = next(c["tc"] for c in grid if (c["row"], c["col"]) == (row, col))
        texts.append(tables.cell_text(tables.cell_content(tc)))
    return texts


def _md_text(text: str) -> str:
    """Plain text of one Markdown line or cell: tags, emphasis, images and escapes removed."""
    text = MD_ESCAPE.sub(r"\1", MD_MARKUP.sub("", re.sub(r"<br\s*/?>", " ", text)))
    return html.unescape(text).strip()


def _md_cells(line: str) -> list[str] | None:
    """Cleaned cells of one table row; None for the separator row."""
    if MD_SEPARATOR.match(line.strip()):
        return None
    return [" ".join(_md_text(cell).split()) for cell in line.strip().strip("|").split("|")]


def _md_heading(text: str) -> tuple[str, str]:
    """(clause number, title): a leading clause number, else as for a ``.docx`` heading."""
    text = MD_RULE.sub("", " ".join(_md_text(text).split()))  # some headings start with "--- "
    number, _, title = text.partition(" ")
    return (number, title) if NUMBERED.match(number) else _split_heading(text)


def parse_markdown(text: str, spec: str, version: str, file: str = "") -> Parsed:
    """Clauses and tables of a GSMA/3GPP ``raw.md``: ``#`` headings, pipe tables, paragraphs.
    Locators are 1-based line numbers in the file."""
    lines = text.splitlines()
    blocks: list[tuple[str, str]] = []
    spans: list[tuple[int, int]] = []
    i = 0
    while i < len(lines):
        start = i
        if lines[i].lstrip().startswith("|"):
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                i += 1
            blocks.append(("tbl", ""))
        else:
            heading = MD_HEADING.match(lines[i])
            plain = "" if lines[i].strip() in {"---", "***"} else _md_text(lines[i])
            blocks.append(("h" if heading and _md_text(heading.group(2)) else "p", plain))
            i += 1
        spans.append((start + 1, i))
    bound = tables.bind([("tbl" if k == "tbl" else "p", t) for k, t in blocks])
    captions = set(bound.values())
    out = _Builder(spec, version, "gsma_md", {"file": file}, "line")
    names = _Tables(spec, version)
    records: list[dict[str, Any]] = []
    unbound = []
    for n, (kind, plain) in enumerate(blocks):
        first, last = spans[n]
        clause = out.current()
        if kind == "tbl":
            rows = [r for r in map(_md_cells, lines[first - 1 : last]) if r is not None]
            found = tables.caption(blocks[bound[n]][1]) if n in bound else None
            address, fields = names.address(clause, found)
            base = {
                "_id": address,
                "spec": spec,
                "version": version,
                "release": int(version.split(".")[0]),
                "clause": clause,
                **fields,
                "parent": None,
                "parser": "gsma_md",
                "source": {"file": file},
                "locator": {
                    "lines": [first, last],
                    "caption_line": spans[bound[n]][0] if n in bound else None,
                    "clause": clause,
                },
            }
            record = tables.from_markdown(rows, base)
            records.append(record)
            out.table([record])
        elif n in captions:
            continue
        elif kind == "h":
            heading = MD_HEADING.match(lines[first - 1])
            assert heading is not None
            out.heading(*_md_heading(heading.group(2)), {"line": first})
        else:
            if (found := tables.caption(plain)) and found[0] == "table":
                unbound.append({"label": found[1], "line": first, "clause": clause})
            out.body(plain)
    return Parsed(out.done(len(lines)), records, unbound)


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
