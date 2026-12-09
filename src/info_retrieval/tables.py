"""Tables of a 3GPP specification as lossless structured records, and two views of them.

A table record holds the grid of one ``w:tbl``: cells with grid coordinates and spans from
``w:gridSpan``, ``w:vMerge`` and ``w:gridBefore``/``w:gridAfter``, and for every cell its
paragraphs (text with line breaks, tabs and symbols; superscript, subscript, strikethrough and
hidden marks; placeholders for images, objects, equations and note references; the paragraph
style), nested tables as child records, header and NOTE rows, the bound caption and a locator.
``to_html`` is the lossless reading form (``from_html`` reads it back); ``render`` is the
compact, lossy retrieval text used inside clause text. ``source_cells`` reads a table from the
XML independently of the parser, for the fidelity check.
"""

import hashlib
import json
import re
from html import escape
from html.parser import HTMLParser
from typing import Any

Record = dict[str, Any]

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
# Paragraph children whose runs are visible text. python-docx's paragraph.text reads only
# w:r and w:hyperlink, and so drops e.g. "APN" held in a w:smartTag in 24.301 headings.
TEXT_CONTAINERS = {"hyperlink", "smartTag", "sdt", "sdtContent", "ins", "fldSimple", "customXml"}
CHARACTERS = {
    "tab": "\t",
    "ptab": "\t",
    "br": "\n",
    "cr": "\n",
    "noBreakHyphen": "\u2011",
    "softHyphen": "\u00ad",
}
OBJECTS = {"drawing": "image", "pict": "image", "object": "embedded", "AlternateContent": "image"}
NOTES = {"footnoteReference": "footnote", "endnoteReference": "endnote"}
MARK_TAGS = {
    "bold": "b",
    "italic": "i",
    "sup": "sup",
    "sub": "sub",
    "strike": "s",
    "hidden": "span",
}
HTML_MARKS = {
    "b": "bold",
    "i": "italic",
    "sup": "sup",
    "sub": "sub",
    "s": "strike",
    "span": "hidden",
}
# "Table 9.9.3.13.1: title" / "Figure 9.9.3.13.1: title". Bound by position, not by style:
# 3GPP uses TH before a table and TF after a figure, but also TF and Normal (audit.tables).
CAPTION = re.compile(r"^(Table|Figure)\s+([0-9A-Z][\w.\-]*\w)\s*:\s*(.*)$", re.DOTALL)
# A label may end in "-n" (e.g. 9.11.4.34-1). A reference is to another specification when
# "TS/TR <number>" stands just before it or "/", "of", "in", "defined in", "(see" + TS/TR
# just after it (correction C2 of experiments/p2_table_extraction.yaml).
REFERENCE = re.compile(
    r"\btable\s+(\d+(?:\.\d+[A-Za-z0-9]*)+(?:-\d+)?|[A-Z](?:\.\d+[A-Za-z0-9]*)+(?:-\d+)?)"
    r"\b(?![.\-]\w)(?!\s*:)"
    r"(?!\s*(?:/|\(see\s+|(?:of|in|defined\s+in)\s+)(?:3GPP\s+)?T[SR]\b)",
    re.IGNORECASE,
)
EXTERNAL_BEFORE = re.compile(
    r"T[SR]\s+\d+\.\d+\w*(?:\s*\[\w+\])?[,:]?\s*(?:clause\s+[\w.]+,?\s*)?$"
)
BITS = [str(b) for b in range(8, 0, -1)]
ROWS = "./w:tr | ./w:sdt/w:sdtContent/w:tr | ./w:customXml/w:tr"
CELLS = "./w:tc | ./w:sdt/w:sdtContent/w:tc | ./w:customXml/w:tc"


def _local(element: Any) -> str:
    return str(element.tag).rsplit("}", 1)[-1]


def _items(element: Any) -> Any:
    """Runs and equations of a paragraph in reading order, through text containers."""
    for child in element:
        tag = _local(child)
        if child.tag in {f"{W}r", f"{M}oMath", f"{M}oMathPara"}:
            yield child
        elif child.tag.startswith(W) and tag in TEXT_CONTAINERS:
            yield from _items(child)


def _marks(run: Any) -> list[str]:
    def on(name: str) -> bool:
        found = run.find(f"{W}rPr/{W}{name}")
        return found is not None and found.get(f"{W}val") not in {"0", "false"}

    align = run.xpath("./w:rPr/w:vertAlign/@w:val")
    kinds = {"superscript": ["sup"], "subscript": ["sub"]}.get(align[0] if align else "", [])
    kinds += ["strike"] * (on("strike") or on("dstrike")) + ["hidden"] * on("vanish")
    return ["bold"] * on("b") + ["italic"] * on("i") + kinds


def paragraph(p: Any) -> Record:
    """One paragraph: ``text``, and when present ``style``, ``marks`` ([start, end, kind],
    kinds bold / italic / sup / sub / strike / hidden, from the run's direct formatting) and
    ``objects`` (``at`` an offset in ``text``)."""
    text = ""
    marks: list[list[Any]] = []
    objects: list[Record] = []
    for item in _items(p):
        if item.tag != f"{W}r":
            objects.append(
                {
                    "at": len(text),
                    "kind": "equation",
                    "text": "".join(t.text or "" for t in item.iter(f"{M}t")),
                }
            )
            continue
        start = len(text)
        for part in item:
            tag = _local(part)
            if part.tag == f"{W}t":
                text += part.text or ""
            elif tag in CHARACTERS:
                text += CHARACTERS[tag]
            elif tag == "sym":
                objects.append(
                    {"at": len(text), "kind": "symbol", "font": part.get(f"{W}font", "")}
                )
                text += chr(int(part.get(f"{W}char", "0"), 16))
            elif tag in OBJECTS:
                names = part.xpath(
                    ".//*[local-name()='docPr']/@name | .//*[local-name()='OLEObject']/@ProgID"
                )
                objects.append(
                    {"at": len(text), "kind": OBJECTS[tag], "name": str(names[0]) if names else ""}
                )
            elif tag in NOTES:
                objects.append({"at": len(text), "kind": NOTES[tag], "id": part.get(f"{W}id", "")})
        for kind in _marks(item) if len(text) > start else []:
            last = next((m for m in reversed(marks) if m[2] == kind), None)
            if last and last[1] == start:
                last[1] = len(text)
            else:
                marks.append([start, len(text), kind])
    found: Record = {"text": text}
    style = _style(p)
    if style:
        found["style"] = style
    if marks:
        found["marks"] = sorted(marks)
    if objects:
        found["objects"] = objects
    return found


def text_of(element: Any) -> str:
    """Visible text of a paragraph: its runs (through smart tags, content controls, simple
    fields, hyperlinks and tracked insertions; deletions excluded), breaks, tabs, symbols."""
    return str(paragraph(element)["text"])


def _style(paragraph: Any) -> str:
    found = paragraph.xpath("./w:pPr/w:pStyle/@w:val")
    return str(found[0]) if found else ""


def _cells(tbl: Any) -> tuple[list[Record], int, int, list[list[int]]]:
    """Grid cells of one table (1-based, top-left of a span), rows, grid columns, and the grid
    positions without a cell: declared by ``w:gridBefore`` / ``w:gridAfter`` or left by a row
    that ends early (Word shows them empty)."""
    cells: list[Record] = []
    covered: set[tuple[int, int]] = set()
    above: dict[int, Record] = {}
    rows = tbl.xpath(ROWS)
    n_cols = len(tbl.findall(f"{W}tblGrid/{W}gridCol"))
    for r, tr in enumerate(rows, 1):
        col = 1 + int((tr.xpath("./w:trPr/w:gridBefore/@w:val") or [0])[0])
        for tc in tr.xpath(CELLS):
            span = int((tc.xpath("./w:tcPr/w:gridSpan/@w:val") or [1])[0])
            merge = tc.xpath("./w:tcPr/w:vMerge")
            if merge and merge[0].get(f"{W}val") in (None, "continue") and col in above:
                above[col]["rowspan"] = r - above[col]["row"] + 1
            else:
                above[col] = {"row": r, "col": col, "rowspan": 1, "colspan": span, "tc": tc}
                cells.append(above[col])
            covered |= {(r, k) for k in range(col, col + span)}
            col += span
        after = int((tr.xpath("./w:trPr/w:gridAfter/@w:val") or [0])[0])
        n_cols = max(n_cols, col - 1 + after)
    absent = [
        [r, k]
        for r in range(1, len(rows) + 1)
        for k in range(1, n_cols + 1)
        if (r, k) not in covered
    ]
    return cells, len(rows), n_cols, absent


def cell_content(tc: Any) -> list[Record]:
    """The paragraphs of a cell in order; a nested table stands as ``{"table": "table~k"}``."""
    found: list[Record] = []
    nested = 0
    for child in tc.xpath("./w:p | ./w:tbl | ./w:sdt/w:sdtContent/w:p | ./w:customXml/w:p"):
        if child.tag == f"{W}tbl":
            nested += 1
            found.append({"table": f"table~{nested}"})
        else:
            found.append(paragraph(child))
    return found


def cell_text(paragraphs: list[Record]) -> str:
    """Plain text of a cell: its paragraphs joined by newlines, a nested table as ``[table~k]``."""
    return "\n".join(p["text"] if "text" in p else f"[{p['table']}]" for p in paragraphs)


def from_docx(tbl: Any, address: str, base: Record, index: dict[Any, int]) -> list[Record]:
    """The record of ``tbl`` (``address`` is its ``_id``) followed by its nested tables."""
    cells, n_rows, n_cols, absent = _cells(tbl)
    children: list[Record] = []
    for cell in cells:
        for k, inner in enumerate(cell["tc"].findall(f"{W}tbl"), 1):
            child = f"{address}/r{cell['row']}c{cell['col']}/table~{k}"
            nested = {**base, "label": None, "kind": "nested", "title": "", "parent": address}
            nested["locator"] = {**base["locator"], "table_index": index[inner]}
            children += from_docx(inner, child, nested, index)
        cell["paragraphs"] = cell_content(cell["tc"])
        cell["text"] = cell_text(cell["paragraphs"])
        cell["styles"] = sorted(
            {p.get("style", "") for p in cell["paragraphs"] if p.get("text", "").strip()}
        )
    first = {c["col"]: c["text"] for c in cells if c["row"] == 1}
    bits = [first.get(k, "") for k in range(1, 9)] == BITS
    header_rows = 1 if bits else 0
    marked = {r for r, tr in enumerate(tbl.xpath(ROWS), 1) if tr.xpath("./w:trPr/w:tblHeader")}
    while not bits and header_rows < n_rows:
        row = [c for c in cells if c["row"] == header_rows + 1]
        if not row or not (
            header_rows + 1 in marked or all(c["styles"] == ["TAH"] for c in row if c["text"])
        ):
            break
        header_rows += 1
    notes = [
        c["text"] for c in cells if c["colspan"] == n_cols and c["styles"] == ["TAN"] and c["text"]
    ]
    record = {
        **base,
        "_id": address,
        "n_rows": n_rows,
        "n_cols": n_cols,
        "header_rows": header_rows,
        "layout": "bits" if bits else "grid",
        "absent": absent,
        "notes": notes,
        "cells": [
            {
                "row": c["row"],
                "col": c["col"],
                "rowspan": c["rowspan"],
                "colspan": c["colspan"],
                "header": c["row"] <= header_rows,
                "paragraphs": c["paragraphs"],
                "text": c["text"],
            }
            for c in cells
        ],
    }
    return [record, *children]


def caption(text: str) -> tuple[str, str, str] | None:
    """(kind, label, title) of a caption paragraph, or None."""
    found = CAPTION.match(text.strip())
    if not found:
        return None
    return found.group(1).lower(), found.group(2), " ".join(found.group(3).split())


def bind(blocks: list[tuple[str, str]]) -> dict[int, int]:
    """Caption block of each table block. ``blocks`` are (kind, text) with kind ``p``/``tbl``.

    A table takes the non-empty paragraph just before it if that is a Table caption, else the
    one just after it if that is a Figure caption (3GPP draws figures as tables with the title
    below). Each caption binds at most once."""
    bound: dict[int, int] = {}
    used: set[int] = set()

    def nearest(start: int, step: int) -> int | None:
        i = start
        while 0 <= i < len(blocks) and blocks[i][0] == "p" and not blocks[i][1].strip():
            i += step
        return i if 0 <= i < len(blocks) and blocks[i][0] == "p" else None

    for i, (kind, _) in enumerate(blocks):
        if kind != "tbl":
            continue
        before, after = nearest(i - 1, -1), nearest(i + 1, 1)
        for j, wanted in ((before, "table"), (after, "figure")):
            found = caption(blocks[j][1]) if j is not None and j not in used else None
            if found and found[0] == wanted:
                bound[i] = j  # type: ignore[assignment]
                used.add(j)  # type: ignore[arg-type]
                break
    return bound


def _grid(record: Record) -> list[list[str]]:
    grid = [[""] * record["n_cols"] for _ in range(record["n_rows"])]
    for c in record["cells"]:
        for r in range(c["row"], min(c["row"] + c["rowspan"], record["n_rows"] + 1)):
            for k in range(c["col"], min(c["col"] + c["colspan"], record["n_cols"] + 1)):
                grid[r - 1][k - 1] = " ".join(c["text"].split())
    return grid


def _bits(record: Record) -> list[str]:
    """Bit-layout rows as "<octet label>: bits 8–5 <field>; bit 4 <field>"."""
    lines = []
    for r in range(record["header_rows"] + 1, record["n_rows"] + 1):
        fields, labels = [], []
        for c in sorted((c for c in record["cells"] if c["row"] == r), key=lambda c: c["col"]):
            text = " ".join(c["text"].split())
            if c["col"] > 8 or not text:
                labels += [text] if text else []
                continue
            high, low = 9 - c["col"], max(9 - (c["col"] + c["colspan"] - 1), 1)
            span = f"bit {high}" if high == low else f"bits {high}–{low}"
            fields.append(f"{span}: {text}")
        if fields:
            lines.append(f"{' '.join(labels) or f'row {r}'}: " + "; ".join(fields))
    return lines


def render(record: Record) -> str:
    """Retrieval text of a table: caption line, then rows. Bit layouts list each field with its
    bit range; other tables are a pipe grid in which a spanned cell's text is repeated in every
    grid position it covers, so each row stands alone and columns stay aligned."""
    kind = record["kind"]
    head = (
        f"{kind.capitalize()} {record['label']}: {record['title']}"
        if kind in {"table", "figure"}
        else f"{kind.capitalize()} table in {record['clause']}"
    )
    if record["layout"] == "bits":
        rows = _bits(record)
    else:
        rows = ["| " + " | ".join(row) + " |" for row in _grid(record)]
    return "\n".join([head, *rows])


def from_markdown(rows: list[list[str]], base: Record) -> Record:
    """Record of one pipe table (cleaned cells, separator row removed). Spans cannot be
    recovered from Markdown, so every cell is 1x1 and ``spans_known`` is false; a table whose
    first row is all empty is a page continuation of the previous one (``continuation``)."""
    continuation = not any(rows[0])
    body = rows[1:] if continuation else rows
    n_cols = max((len(r) for r in body), default=0)
    cells: list[Record] = [
        {
            "row": r,
            "col": k,
            "rowspan": 1,
            "colspan": 1,
            "header": r == 1 and not continuation,
            "paragraphs": [{"text": t}],
            "text": t,
        }
        for r, row in enumerate(body, 1)
        for k, t in enumerate(row, 1)
    ]
    covered = {(c["row"], c["col"]) for c in cells}
    return {
        **base,
        "n_rows": len(body),
        "n_cols": n_cols,
        "header_rows": 0 if continuation else 1,
        "layout": "grid",
        "absent": [
            [r, k]
            for r in range(1, len(body) + 1)
            for k in range(1, n_cols + 1)
            if (r, k) not in covered
        ],
        "spans_known": False,
        "continuation": continuation,
        "notes": [c["text"] for c in cells if c["col"] == 1 and c["text"].startswith("NOTE")],
        "cells": cells,
    }


def reference_matches(text: str) -> list[re.Match[str]]:
    """In-text references "table x.y.z" that do not point to another specification."""
    return [
        m
        for m in REFERENCE.finditer(text)
        if not EXTERNAL_BEFORE.search(text[max(0, m.start() - 40) : m.start()])
    ]


def references(text: str) -> list[str]:
    """Labels of in-text references "table x.y.z" that do not point to another specification."""
    return [m.group(1) for m in reference_matches(text)]


def _content(p: Record) -> str:
    """HTML of one paragraph's text: marks as sup/sub/s/span.hidden, objects as empty spans."""
    text, marks, objects = p["text"], p.get("marks", []), p.get("objects", [])
    cuts = sorted(
        {0, len(text), *(m[0] for m in marks), *(m[1] for m in marks), *(o["at"] for o in objects)}
    )
    out = []
    for a, b in zip(cuts, [*cuts[1:], None], strict=True):
        out += [
            f"<span class=\"object\" data-object='{escape(json.dumps(o, sort_keys=True))}'></span>"
            for o in objects
            if o["at"] == a
        ]
        if b is None:
            break
        kinds = [k for k in MARK_TAGS if any(m[0] <= a and b <= m[1] and m[2] == k for m in marks)]
        piece = escape(text[a:b], quote=False).replace("\n", "<br>")
        opened = "".join(
            f"<{MARK_TAGS[k]}{' class="hidden"' if k == 'hidden' else ''}>" for k in kinds
        )
        closed = "".join(f"</{MARK_TAGS[k]}>" for k in reversed(kinds))
        out.append(opened + piece + closed)
    return "".join(out)


def _class(style: str) -> str:
    return f' class="{escape(style)}"' if style else ""


def to_html(record: Record, children: dict[str, Record]) -> str:
    """Lossless HTML of a table record: <caption>, one <tr> per grid row, <th>/<td> with
    rowspan/colspan and ``id`` = cell address, a <p> per paragraph (class = paragraph style),
    nested tables in place; the record's other fields in ``data-record``."""
    meta = escape(json.dumps({k: v for k, v in record.items() if k != "cells"}, sort_keys=True))
    parts = [f"<table id=\"{escape(record['_id'])}\" data-record='{meta}'>"]
    if record["kind"] in {"table", "figure"}:
        head = f"{record['kind'].capitalize()} {record['label']}: {record['title']}"
        parts.append(f"<caption>{escape(head)}</caption>")
    for r in range(1, record["n_rows"] + 1):
        parts.append("<tr>")
        for c in sorted((c for c in record["cells"] if c["row"] == r), key=lambda c: c["col"]):
            tag = "th" if c["header"] else "td"
            address = f"{record['_id']}/r{c['row']}c{c['col']}"
            body = "".join(
                to_html(children[f"{address}/{p['table']}"], children)
                if "table" in p
                else f"<p{_class(p.get('style', ''))}>{_content(p)}</p>"
                for p in c["paragraphs"]
            )
            parts.append(
                f'<{tag} id="{escape(address)}" data-row="{c["row"]}" data-col="{c["col"]}"'
                f' rowspan="{c["rowspan"]}" colspan="{c["colspan"]}">{body}</{tag}>'
            )
        parts.append("</tr>")
    return "".join([*parts, "</table>"])


class _Reader(HTMLParser):
    """Reads ``to_html`` output back into records (outer first, then nested in order)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.records: list[Record] = []
        self.stack: list[Record] = []
        self.cells: list[Record] = []
        self.paragraph: Record | None = None
        self.open: list[str] = []
        self.starts: dict[str, int] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        if tag == "table":
            record = {**json.loads(found["data-record"] or "{}"), "cells": []}
            if self.cells:
                self.cells[-1]["paragraphs"].append({"table": record["_id"].rsplit("/", 1)[1]})
            self.records.append(record)
            self.stack.append(record)
        elif tag in {"td", "th"}:
            cell: Record = {k: int(found[f"data-{k}"] or 0) for k in ("row", "col")}
            cell |= {k: int(found[k] or 1) for k in ("rowspan", "colspan")}
            cell |= {"header": tag == "th", "paragraphs": []}
            self.stack[-1]["cells"].append(cell)
            self.cells.append(cell)
        elif tag == "p":
            self.paragraph = {"text": ""} | (
                {"style": found["class"]} if found.get("class") else {}
            )
            self.cells[-1]["paragraphs"].append(self.paragraph)
        elif tag == "br" and self.paragraph is not None:
            self.paragraph["text"] += "\n"
        elif tag == "span" and found.get("class") == "object" and self.paragraph is not None:
            obj = json.loads(found["data-object"] or "{}")
            self.paragraph.setdefault("objects", []).append(obj)
        elif self.paragraph is not None and tag in HTML_MARKS:
            kind = HTML_MARKS[tag]
            self.open.append(kind)
            self.starts[kind] = len(self.paragraph["text"])

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            self.stack.pop()
        elif tag in {"td", "th"}:
            cell = self.cells.pop()
            cell["text"] = cell_text(cell["paragraphs"])
        elif tag == "p" and self.paragraph is not None:
            if "marks" in self.paragraph:
                self.paragraph["marks"].sort()
            self.paragraph = None
        elif self.paragraph is not None and tag in HTML_MARKS and self.open:
            kind = self.open.pop()
            start, end = self.starts.pop(kind), len(self.paragraph["text"])
            marks = self.paragraph.setdefault("marks", [])
            last = next((m for m in reversed(marks) if m[2] == kind), None)
            if last and last[1] == start:
                last[1] = end
            elif end > start:
                marks.append([start, end, kind])

    def handle_data(self, data: str) -> None:
        if self.paragraph is not None:
            self.paragraph["text"] += data


def from_html(text: str) -> list[Record]:
    reader = _Reader()
    reader.feed(text)
    return reader.records


def source_cells(tbl: Any) -> dict[tuple[int, int], tuple[int, int, list[str]]]:
    """Read a table from the XML without the parser: every grid position -> (row, col of the
    cell that covers it, that cell's paragraph texts). Text is every w:t, w:tab, w:br/w:cr,
    w:noBreakHyphen, w:softHyphen and w:sym under the paragraph, outside nested tables,
    deletions, moved-from text and text boxes."""
    found: dict[tuple[int, int], tuple[int, int, list[str]]] = {}
    origin: dict[int, tuple[int, int, list[str]]] = {}
    skip = {f"{W}del", f"{W}moveFrom", f"{W}txbxContent", f"{W}tbl"}
    for r, tr in enumerate(tbl.xpath(ROWS), 1):
        col = 1 + int((tr.xpath("./w:trPr/w:gridBefore/@w:val") or [0])[0])
        for tc in tr.xpath(CELLS):
            span = int((tc.xpath("./w:tcPr/w:gridSpan/@w:val") or [1])[0])
            merge = tc.xpath("./w:tcPr/w:vMerge")
            if not (merge and merge[0].get(f"{W}val") in (None, "continue") and col in origin):
                texts = [_plain(p, skip) for p in tc.iter(f"{W}p") if not _within(p, tc, skip)]
                origin[col] = (r, col, texts)
            for k in range(col, col + span):
                found[(r, k)] = origin[col]
            col += span
    return found


def _within(element: Any, stop: Any, tags: set[str]) -> bool:
    """True if an ancestor of ``element`` below ``stop`` has one of ``tags``."""
    parent = element.getparent()
    while parent is not None and parent is not stop:
        if parent.tag in tags:
            return True
        parent = parent.getparent()
    return False


def _plain(p: Any, skip: set[str]) -> str:
    out = []
    for e in p.iter():
        if _within(e, p, skip):
            continue
        tag = _local(e)
        if e.tag == f"{W}t":
            out.append(e.text or "")
        elif e.tag.startswith(W) and tag in CHARACTERS and e.getparent().tag == f"{W}r":
            out.append(CHARACTERS[tag])
        elif e.tag == f"{W}sym":
            out.append(chr(int(e.get(f"{W}char", "0"), 16)))
    return "".join(out)


def _continues(tc: Any) -> bool:
    merge = tc.xpath("./w:tcPr/w:vMerge")
    return bool(merge) and merge[0].get(f"{W}val") in (None, "continue")


def _own(tbl: Any) -> list[Any]:
    """Elements of a table outside its nested tables and text boxes, in document order."""
    return [e for e in tbl.iter() if not _within(e, tbl, {f"{W}tbl"}) and e is not tbl]


def source_inventory(tbl: Any) -> dict[str, int]:
    """Counts of what one w:tbl holds, read from the XML (nested tables are counted in their
    own records): cells, paragraphs, breaks, tabs, special characters, marked characters,
    non-text content, note references, header and note styles, tracked and hidden text."""
    own = _own(tbl)
    count: dict[str, int] = dict.fromkeys(INVENTORY, 0)
    boxed = {f"{W}txbxContent"}
    merged = [tc for tc in own if tc.tag == f"{W}tc" and _continues(tc)]
    for tc in merged:  # a vertically merged cell's own paragraphs: Word shows the first cell's
        count["merged_away_paragraphs"] += len(tc.findall(f"{W}p"))
        count["merged_away_chars"] += sum(len(_plain(p, set())) for p in tc.findall(f"{W}p"))
    hidden = {id(p) for tc in merged for p in tc.findall(f"{W}p")}
    for e in own:
        tag, inside_box = _local(e), _within(e, tbl, boxed)
        if e.tag == f"{W}p" and id(e) not in hidden:
            key = "text_box_paragraphs" if inside_box else "paragraphs"
            count[key] += 1
            count["TAH_paragraphs"] += _style(e) == "TAH" and not inside_box
            count["TAN_paragraphs"] += _style(e) == "TAN" and not inside_box
        if inside_box or _within(e, tbl, {f"{W}del", f"{W}moveFrom"}):
            continue
        if e.tag.startswith(W) and tag in CHARACTERS and e.getparent().tag == f"{W}r":
            count[{"ptab": "tab", "cr": "br"}.get(tag, tag)] += 1
        elif e.tag == f"{W}sym":
            count["sym"] += 1
        elif e.tag == f"{W}t":
            count["nbsp"] += (e.text or "").count("\u00a0")
        elif e.tag == f"{W}r":
            n = len(_plain(e, set()))
            for kind in _marks(e):
                count[f"{kind}_chars"] += n
            for part in e:
                if _local(part) in OBJECTS:
                    count[OBJECTS[_local(part)]] += 1
                elif _local(part) in NOTES:
                    count[NOTES[_local(part)]] += 1
        elif e.tag == f"{M}oMathPara" or (
            e.tag == f"{M}oMath" and not _within(e, tbl, {f"{M}oMathPara"})
        ):
            count["equation"] += 1
        elif e.tag == f"{W}ins":
            count["insertions"] += 1
        elif tag in {"tblHeader"} and e.tag.startswith(W):
            count["header_rows_marked"] += 1
    count["deletions"] = sum(1 for e in own if e.tag in {f"{W}del", f"{W}moveFrom"})
    count["cells"] = len(_cells(tbl)[0])
    return count


INVENTORY = [
    *["cells", "paragraphs", "text_box_paragraphs", "br", "tab", "noBreakHyphen", "softHyphen"],
    *["sym", "nbsp", "sup_chars", "sub_chars", "strike_chars", "hidden_chars", "image"],
    *["embedded", "equation", "footnote", "endnote", "TAH_paragraphs", "TAN_paragraphs"],
    *["header_rows_marked", "bold_chars", "italic_chars", "insertions", "deletions"],
    *["merged_away_paragraphs", "merged_away_chars"],
]
# Counted in the source but deliberately not stored (or stored as their effect only).
# merged_away_paragraphs: the empty paragraph every vMerge continuation cell holds; any text in
# such a cell (merged_away_chars, which must stay 0) would be lost and is a mismatch.
NOT_STORED = {"insertions", "deletions", "header_rows_marked"}
NOT_STORED |= {"merged_away_paragraphs"}


def stored_inventory(record: Record) -> dict[str, int]:
    """The same counts as ``source_inventory``, from a stored record."""
    count: dict[str, int] = dict.fromkeys(INVENTORY, 0)
    count["cells"] = len(record["cells"])
    for cell in record["cells"]:
        for p in cell.get("paragraphs", []):
            if "table" in p:
                continue
            text = p["text"]
            count["paragraphs"] += 1
            count["br"] += text.count("\n")
            count["tab"] += text.count("\t")
            count["noBreakHyphen"] += text.count("\u2011")
            count["softHyphen"] += text.count("\u00ad")
            count["nbsp"] += text.count("\u00a0")
            count["TAH_paragraphs"] += p.get("style") == "TAH"
            count["TAN_paragraphs"] += p.get("style") == "TAN"
            for start, end, kind in p.get("marks", []):
                count[f"{kind}_chars"] += end - start
            for obj in p.get("objects", []):
                count["sym" if obj["kind"] == "symbol" else obj["kind"]] += 1
    return count


def round_trip(tbl: Any, record: Record) -> list[str]:
    """Categories in which the stored record differs from the XML read by ``source_cells``:
    ``grid`` (shape or which cell covers each position) and ``text`` (paragraph texts)."""
    source = source_cells(tbl)
    rebuilt: dict[tuple[int, int], tuple[int, int, list[str]]] = {}
    for c in record["cells"]:
        texts = [p["text"] for p in c.get("paragraphs", []) if "text" in p]
        for r in range(c["row"], c["row"] + c["rowspan"]):
            for k in range(c["col"], c["col"] + c["colspan"]):
                rebuilt[(r, k)] = (c["row"], c["col"], texts)
    grid = {k: v[:2] for k, v in source.items()} != {k: v[:2] for k, v in rebuilt.items()}
    text = {v[:2]: v[2] for v in source.values()} != {v[:2]: v[2] for v in rebuilt.values()}
    return ["grid"] * grid + ["text"] * text


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
