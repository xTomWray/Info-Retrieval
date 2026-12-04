"""Download pinned source data and convert it to the collection layout.

Each source in params.yaml has a ``kind``: ``huggingface`` (a dataset repository, a
revision and a converter) or ``tgpp`` (3GPP specifications at explicit versions, parsed
into clauses). What was fetched is written to ``source.json`` next to the data.
"""

import io
import json
import string
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from info_retrieval import specdoc

Rows = list[dict[str, Any]]


USER_AGENT = "info-retrieval/0.1 (research; https://github.com/xTomWray/Info-Retrieval)"


def _get(url: str) -> bytes:
    """Read a URL built from tracked parameters. Some servers refuse the default agent."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(request) as response:  # noqa: S310
        payload: bytes = response.read()
    return payload


def resolve_commit(base_url: str, repo: str, revision: str) -> str:
    """Ask the hub which commit a revision points to; fall back to the revision itself."""
    url = f"{base_url}/api/datasets/{repo}/revision/{revision}"
    try:
        return str(json.loads(_get(url))["sha"])
    except (OSError, KeyError, ValueError):
        return revision


def download(base_url: str, repo: str, revision: str, files: list[str], dest: Path) -> str:
    """Fetch ``files`` into ``dest`` at one resolved commit and return that commit."""
    dest.mkdir(parents=True, exist_ok=True)
    commit = resolve_commit(base_url, repo, revision)
    for name in files:
        url = f"{base_url}/datasets/{repo}/resolve/{commit}/{name}"
        (dest / Path(name).name).write_bytes(_get(url))
    return commit


def _rows(path: Path) -> Rows:
    rows: Rows = pq.read_table(path).to_pylist()
    return rows


def _write_jsonl(rows: Rows, path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def convert_telco_dpr(raw: Path, out: Path) -> dict[str, int]:
    """Telco-DPR: small + extended corpus, all queries, and qrels per split.

    Passage fields are kept apart (``text`` may be empty); runs choose which to index.
    ``qrels.tsv`` holds the test split, ``qrels_train.tsv`` the train split.
    """
    corpus: Rows = [
        {
            "_id": row["id"],
            "text": (row.get("text") or "").strip(),
            "section": row.get("Section_name") or "",
            "document": row.get("Document_title") or "",
            "release": row.get("Document_release"),
            "table": row.get("Table") or "",
            "table_summary": row.get("Table_summary") or "",
        }
        for row in _rows(raw / "corpus-00000-of-00001.parquet")
        + _rows(raw / "extended-00000-of-00001.parquet")
    ]
    queries = [
        {"_id": row["id"], "text": row["question"], "answer": row.get("answer")}
        for row in _rows(raw / "queries-00000-of-00001.parquet")
    ]
    _write_jsonl(corpus, out / "corpus.jsonl")
    _write_jsonl(queries, out / "queries.jsonl")
    counts = {
        "documents": len(corpus),
        "empty_text": sum(1 for row in corpus if not row["text"]),
        "table_summaries": sum(1 for row in corpus if row["table_summary"]),
        "queries": len(queries),
    }
    for split, name in (("test", "qrels.tsv"), ("train", "qrels_train.tsv")):
        qrels = _rows(raw / f"{split}-00000-of-00001.parquet")
        with (out / name).open("w", encoding="utf-8", newline="\n") as handle:
            for row in sorted(qrels, key=lambda r: (r["query_id"], r["corpus_id"])):
                handle.write(f"{row['query_id']}\t{row['corpus_id']}\t1\n")
        counts[f"{split}_qrels"] = len(qrels)
        counts[f"{split}_queries"] = len({row["query_id"] for row in qrels})
    return counts


CONVERTERS: dict[str, Callable[[Path, Path], dict[str, int]]] = {"telco_dpr": convert_telco_dpr}


def _fetch_huggingface(spec: dict[str, Any], out: Path) -> dict[str, Any]:
    commit = download(spec["base_url"], spec["repo"], spec["revision"], spec["files"], out / "raw")
    counts = CONVERTERS[spec["converter"]](out / "raw", out)
    return {"repo": spec["repo"], "revision": spec["revision"], "commit": commit, **counts}


VERSION_DIGITS = string.digits + string.ascii_lowercase


def tgpp_url(base_url: str, spec: str, version: str) -> str:
    """Archive URL of one specification version, e.g. 24.501 at 15.7.0 -> 24501-f70.zip."""
    code = "".join(VERSION_DIGITS[int(part)] for part in version.split("."))
    series = spec.split(".")[0]
    return f"{base_url}/{series}_series/{spec}/{spec.replace('.', '')}-{code}.zip"


def _fetch_tgpp(spec: dict[str, Any], out: Path) -> dict[str, Any]:
    (out / "raw").mkdir(parents=True, exist_ok=True)
    clauses: Rows = []
    documents: Rows = []
    for number, versions in spec["specs"].items():
        for version in versions:
            url = tgpp_url(spec["base_url"], number, version)
            payload = _get(url)
            (out / "raw" / url.rsplit("/", 1)[1]).write_bytes(payload)
            archive = zipfile.ZipFile(io.BytesIO(payload))
            members = sorted(n for n in archive.namelist() if n.lower().endswith(".docx"))
            parsed: Rows = []
            for member in members:
                parsed += specdoc.parse(io.BytesIO(archive.read(member)), number, version)
            clauses += parsed
            documents.append(
                {
                    "spec": number,
                    "version": version,
                    "files": members,
                    "other_files": sorted(set(archive.namelist()) - set(members)),
                    "clauses": len(parsed),
                    "empty_clauses": sum(1 for c in parsed if not c["text"]),
                    "repeated_numbers": sum(1 for c in parsed if "~" in c["clause"]),
                    "tables": sum(c["tables"] for c in parsed),
                    "characters": sum(len(c["text"]) for c in parsed),
                }
            )
    _write_jsonl(clauses, out / "corpus.jsonl")
    return {"documents": documents, "clauses": len(clauses)}


FETCHERS: dict[str, Callable[[dict[str, Any], Path], dict[str, Any]]] = {
    "huggingface": _fetch_huggingface,
    "tgpp": _fetch_tgpp,
}


def fetch(name: str, spec: dict[str, Any], data_root: Path) -> dict[str, Any]:
    out = data_root / name
    record = {"kind": spec["kind"], **FETCHERS[spec["kind"]](spec, out)}
    (out / "source.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record
