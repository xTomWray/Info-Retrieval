"""Download a pinned dataset and convert it to the collection layout.

Each source in params.yaml names a Hugging Face dataset repository, a revision and a
converter. The resolved commit is written to ``source.json`` next to the data so a run
on ``main`` can be pinned afterwards.
"""

import json
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

Rows = list[dict[str, Any]]


def resolve_commit(base_url: str, repo: str, revision: str) -> str:
    """Ask the hub which commit a revision points to; fall back to the revision itself."""
    url = f"{base_url}/api/datasets/{repo}/revision/{revision}"
    try:
        with urllib.request.urlopen(url) as response:  # noqa: S310 - URL built from tracked params
            return str(json.load(response)["sha"])
    except (OSError, KeyError, ValueError):
        return revision


def download(base_url: str, repo: str, revision: str, files: list[str], dest: Path) -> str:
    """Fetch ``files`` into ``dest`` at one resolved commit and return that commit."""
    dest.mkdir(parents=True, exist_ok=True)
    commit = resolve_commit(base_url, repo, revision)
    for name in files:
        url = f"{base_url}/datasets/{repo}/resolve/{commit}/{name}"
        with urllib.request.urlopen(url) as response:  # noqa: S310 - URL built from tracked params
            (dest / Path(name).name).write_bytes(response.read())
    return commit


def _rows(path: Path) -> Rows:
    rows: Rows = pq.read_table(path).to_pylist()
    return rows


def _write_jsonl(rows: Rows, path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def convert_telco_dpr(raw: Path, out: Path) -> dict[str, int]:
    """Telco-DPR: small + extended corpus, and the queries of the test split.

    A passage whose ``text`` is empty falls back to its table summary, then the table.
    """
    fallbacks = 0
    corpus: Rows = []
    for row in _rows(raw / "corpus-00000-of-00001.parquet") + _rows(
        raw / "extended-00000-of-00001.parquet"
    ):
        text = (row.get("text") or "").strip()
        if not text:
            text = (row.get("Table_summary") or row.get("Table") or "").strip()
            fallbacks += 1
        corpus.append(
            {
                "_id": row["id"],
                "text": text,
                "section": row.get("Section_name"),
                "document": row.get("Document_title"),
                "release": row.get("Document_release"),
                "has_table": bool(row.get("Table")),
            }
        )
    qrels = _rows(raw / "test-00000-of-00001.parquet")
    wanted = {row["query_id"] for row in qrels}
    queries = [
        {"_id": row["id"], "text": row["question"], "answer": row.get("answer")}
        for row in _rows(raw / "queries-00000-of-00001.parquet")
        if row["id"] in wanted
    ]
    _write_jsonl(corpus, out / "corpus.jsonl")
    _write_jsonl(queries, out / "queries.jsonl")
    with (out / "qrels.tsv").open("w", encoding="utf-8", newline="\n") as handle:
        for row in sorted(qrels, key=lambda r: (r["query_id"], r["corpus_id"])):
            handle.write(f"{row['query_id']}\t{row['corpus_id']}\t1\n")
    return {
        "documents": len(corpus),
        "queries": len(queries),
        "qrels": len(qrels),
        "text_fallbacks": fallbacks,
    }


CONVERTERS: dict[str, Callable[[Path, Path], dict[str, int]]] = {"telco_dpr": convert_telco_dpr}


def fetch(name: str, spec: dict[str, Any], data_root: Path) -> dict[str, Any]:
    out = data_root / name
    raw = out / "raw"
    commit = download(spec["base_url"], spec["repo"], spec["revision"], spec["files"], raw)
    counts = CONVERTERS[spec["converter"]](raw, out)
    record = {"repo": spec["repo"], "revision": spec["revision"], "commit": commit, **counts}
    (out / "source.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record
