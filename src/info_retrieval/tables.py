"""Tables of a 3GPP specification as structured records, and their retrieval text.

A table record holds the grid of one ``w:tbl`` (or one Markdown pipe table): cells with grid
coordinates and spans from ``w:gridSpan`` and ``w:vMerge``, header rows, NOTE rows, nested
tables as child records, the bound caption, and a locator back into the original file.
``render`` turns a record into retrieval text; it is the only place that decides layout.
"""

import hashlib
import re
from collections import Counter
from typing import Any

Record = dict[str, Any]

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# Paragraph children whose runs are visible text. python-docx's paragraph.text reads only
# w:r and w:hyperlink, and so drops e.g. "APN" held in a w:smartTag in 24.301 headings.
TEXT_CONTAINERS = {"hyperlink", "smartTag", "sdt", "sdtContent", "ins", "fldSimple", "customXml"}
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


def text_of(element: Any) -> str:
    """Visible text of a paragraph (or container): its runs, including runs inside smart tags,
    content controls, simple fields, hyperlinks and tracked insertions; deletions excluded."""
    parts = []
    for child in element:
        tag = child.tag.removeprefix(W)
        if tag == "r":
            parts.append(child.text)
        elif tag in TEXT_CONTAINERS:
            parts.append(text_of(child))
    return "".join(parts)


def _style(paragraph: Any) -> str:
    found = paragraph.xpath("./w:pPr/w:pStyle/@w:val")
    return str(found[0]) if found else ""


def _cells(tbl: Any) -> tuple[list[Record], int, int, list[list[int]]]:
    """Grid cells of one table (1-based, top-left of a span), rows, grid columns, and the grid
    positions a row declares absent with ``w:gridBefore`` / ``w:gridAfter``."""
    cells: list[Record] = []
    absent: list[list[int]] = []
    above: dict[int, Record] = {}
    rows = tbl.findall(f"{W}tr")
    n_cols = len(tbl.findall(f"{W}tblGrid/{W}gridCol"))
    for r, tr in enumerate(rows, 1):
        before = int((tr.xpath("./w:trPr/w:gridBefore/@w:val") or [0])[0])
        after = int((tr.xpath("./w:trPr/w:gridAfter/@w:val") or [0])[0])
        absent += [[r, k] for k in range(1, before + 1)]
        col = 1 + before
        for tc in tr.xpath("./w:tc | ./w:sdt/w:sdtContent/w:tc | ./w:customXml/w:tc"):
            span = int((tc.xpath("./w:tcPr/w:gridSpan/@w:val") or [1])[0])
            merge = tc.xpath("./w:tcPr/w:vMerge")
            if merge and merge[0].get(f"{W}val") in (None, "continue") and col in above:
                above[col]["rowspan"] = r - above[col]["row"] + 1
            else:
                above[col] = {"row": r, "col": col, "rowspan": 1, "colspan": span, "tc": tc}
                cells.append(above[col])
            col += span
        absent += [[r, k] for k in range(col, col + after)]
        n_cols = max(n_cols, col - 1 + after)
    return cells, len(rows), n_cols, absent


def cell_text(tc: Any) -> str:
    """Text of one cell: its paragraphs, and ``[table~k]`` where its k-th nested table stands
    (that table's address is the cell address followed by ``/table~k``)."""
    lines = []
    for child in tc:
        if child.tag == f"{W}p":
            lines.append(text_of(child).strip())
        elif child.tag == f"{W}tbl":
            lines.append(f"[table~{sum(1 for x in lines if x.startswith('[table~')) + 1}]")
    return "\n".join(line for line in lines if line)


def tiles(cells: list[Record], n_rows: int, n_cols: int, absent: list[list[int]]) -> bool:
    """True if the cells and the declared-absent positions cover the n_rows x n_cols grid
    once each: no gaps, no overlaps."""
    found = faults({"cells": cells, "n_rows": n_rows, "n_cols": n_cols, "absent": absent})
    return not any(found.values())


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
        cell["text"] = cell_text(cell["tc"])
        styles = {_style(p) for p in cell["tc"].iter(f"{W}p") if text_of(p).strip()}
        cell["styles"] = sorted(styles)
    first = {c["col"]: c["text"] for c in cells if c["row"] == 1}
    bits = [first.get(k, "") for k in range(1, 9)] == BITS
    header_rows = 1 if bits else 0
    marked = {
        r for r, tr in enumerate(tbl.findall(f"{W}tr"), 1) if tr.xpath("./w:trPr/w:tblHeader")
    }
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
        "tiles": tiles(cells, n_rows, n_cols, absent),
        "absent": absent,
        "notes": notes,
        "cells": [
            {
                "row": c["row"],
                "col": c["col"],
                "rowspan": c["rowspan"],
                "colspan": c["colspan"],
                "header": c["row"] <= header_rows,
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
            "text": t,
        }
        for r, row in enumerate(body, 1)
        for k, t in enumerate(row, 1)
    ]
    return {
        **base,
        "n_rows": len(body),
        "n_cols": n_cols,
        "header_rows": 0 if continuation else 1,
        "layout": "grid",
        "tiles": tiles(cells, len(body), n_cols, []),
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


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def faults(record: Record) -> dict[str, int]:
    """Grid positions covered by no cell and not declared absent (gaps), covered more than
    once (overlaps), or covered outside the grid (outside)."""
    seen: Counter[tuple[int, int]] = Counter((r, k) for r, k in record.get("absent", []))
    for c in record["cells"]:
        for r in range(c["row"], c["row"] + c["rowspan"]):
            for k in range(c["col"], c["col"] + c["colspan"]):
                seen[(r, k)] += 1
    inside = {
        (r, k) for r in range(1, record["n_rows"] + 1) for k in range(1, record["n_cols"] + 1)
    }
    return {
        "gaps": len(inside - set(seen)),
        "overlaps": sum(1 for n in seen.values() if n > 1),
        "outside": len(set(seen) - inside),
    }


def units(
    records: list[Record], options: Record, titles: dict[str, str] | None = None
) -> list[tuple[str, str, str]]:
    """Retrieval units (unit id, table id, text). ``unit: table`` (default) is one unit per
    table, its rendering. ``unit: row`` is one unit per data row of a grid table: the caption
    line, the header rows and that row, so each row can be found and read on its own; a bit
    layout or a table without data rows stays one unit. Tables owned by a clause whose title
    (``titles``: clause address -> title) ends with one of ``skip_clause_titles`` give no unit
    (annex titles read "Annex G (informative): Change history"). ``address: true`` starts
    every unit with "TS <spec> version <version> clause <number> <clause title>"."""
    skip = tuple(t.casefold() for t in options.get("skip_clause_titles", []))
    found = []
    for record in records:
        if skip and (titles or {}).get(record["clause"], "").casefold().endswith(skip):
            continue
        text = render(record)
        if options.get("address"):
            clause = record["clause"].split("#", 1)[1]
            title = (titles or {}).get(record["clause"], "")
            text = (
                f"TS {record['spec']} version {record['version']} clause {clause} {title}\n{text}"
            )
        lines = text.split("\n")
        head = lines[: 1 + bool(options.get("address")) + record["header_rows"]]
        if options.get("unit") != "row" or record["layout"] != "grid" or len(lines) <= len(head):
            found.append((record["_id"], record["_id"], text))
            continue
        for r, line in enumerate(lines[len(head) :], record["header_rows"] + 1):
            found.append((f"{record['_id']}/r{r}", record["_id"], "\n".join([*head, line])))
    return found


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _header(record: Record, col: int) -> str:
    """Text of the header cells above grid column ``col``, top to bottom, repeats dropped."""
    parts: list[str] = []
    for c in sorted(record["cells"], key=lambda c: c["row"]):
        if c["header"] and c["col"] <= col < c["col"] + c["colspan"]:
            text = " ".join(c["text"].split())
            if text and text not in parts:
                parts.append(text)
    return " ".join(parts)


def probes(records: list[Record]) -> tuple[list[Record], Counter[str]]:
    """Cell-lookup questions "<row key> <column header>" with gold (table, cell address).

    A table qualifies if it has a header row, a grid layout and data rows; the key is the text
    of column 1. A candidate is skipped (and counted) if its key is empty or repeated in the
    table, its header is empty, the value is empty, or the grid position is covered by a span
    starting elsewhere."""
    found: list[Record] = []
    skipped: Counter[str] = Counter()
    for record in records:
        if not record["header_rows"] or record["layout"] != "grid" or record["n_cols"] < 2:
            continue
        origin = {(c["row"], c["col"]): c for c in record["cells"]}
        cover = {}
        for c in record["cells"]:
            for r in range(c["row"], c["row"] + c["rowspan"]):
                for k in range(c["col"], c["col"] + c["colspan"]):
                    cover[(r, k)] = c
        rows = range(record["header_rows"] + 1, record["n_rows"] + 1)
        keys = Counter(_norm(cover[(r, 1)]["text"]) for r in rows if (r, 1) in cover)
        for r in rows:
            key = " ".join(cover[(r, 1)]["text"].split()) if (r, 1) in cover else ""
            for k in range(2, record["n_cols"] + 1):
                cell, header = origin.get((r, k)), _header(record, k)
                reason = (
                    "empty key"
                    if not key
                    else "repeated key"
                    if keys[_norm(key)] > 1
                    else "empty header"
                    if not header
                    else "spanned position"
                    if cell is None
                    else "empty value"
                    if not cell["text"].strip()
                    else ""
                )
                if reason:
                    skipped[reason] += 1
                    continue
                assert cell is not None
                found.append(
                    {
                        "qid": f"{record['_id']}/r{r}c{k}",
                        "text": f"{key} {header}",
                        "table": record["_id"],
                        "document": f"{record['spec']}@{record['version']}",
                        "key": key,
                        "header": header,
                        "value": " ".join(cell["text"].split()),
                    }
                )
    return found, skipped


def near_duplicates(records: list[Record], threshold: float) -> dict[str, dict[str, float]]:
    """Tables of the same spec, in another clause or version, with the same header row text and
    at least ``threshold`` of grid positions holding identical cell text."""
    groups: dict[tuple[str, str], list[Record]] = {}
    for r in records:
        if r["header_rows"]:
            heads = "|".join(_header(r, k) for k in range(1, r["n_cols"] + 1))
            groups.setdefault((r["spec"], heads), []).append(r)
    cells = {
        r["_id"]: {(c["row"], c["col"]): _norm(c["text"]) for c in r["cells"]} for r in records
    }
    found: dict[str, dict[str, float]] = {}
    for group in groups.values():
        for i, a in enumerate(group):
            for b in group[i + 1 :]:
                if (a["clause"].split("#")[1], a["version"]) == (
                    b["clause"].split("#")[1],
                    b["version"],
                ):
                    continue
                x, y = cells[a["_id"]], cells[b["_id"]]
                same = sum(1 for p, t in x.items() if y.get(p) == t)
                share = round(same / max(len(x), len(y), 1), 4)
                if share >= threshold:
                    found.setdefault(a["_id"], {})[b["_id"]] = share
                    found.setdefault(b["_id"], {})[a["_id"]] = share
    return found


def answerable(probe: Record, text: str) -> bool:
    """True if the unit text holds the probe's value, column header and row key."""
    unit = _norm(text)
    return all(_norm(probe[k]) in unit for k in ("value", "header", "key"))
