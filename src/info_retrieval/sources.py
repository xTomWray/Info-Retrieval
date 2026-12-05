"""Download pinned source data and convert it to the collection layout.

Each source in params.yaml has a ``kind``: ``huggingface`` (a dataset repository, a
revision and a converter) or ``tgpp`` (3GPP specifications at explicit versions, parsed
into clauses). What was fetched is written to ``source.json`` next to the data.

``files`` of a ``huggingface`` source is a list (each file is stored by its name) or a
mapping from a label to a path (each file is stored at its path; the converter reads the
labels). Only the named files are downloaded, never the whole repository.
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


def download(
    base_url: str, repo: str, revision: str, files: list[str] | dict[str, str], dest: Path
) -> str:
    """Fetch ``files`` into ``dest`` at one resolved commit and return that commit.

    A list is stored flat by file name; the paths of a mapping are kept below ``dest``.
    """
    commit = resolve_commit(base_url, repo, revision)
    for name in files.values() if isinstance(files, dict) else files:
        url = f"{base_url}/datasets/{repo}/resolve/{commit}/{name}"
        target = dest / (name if isinstance(files, dict) else Path(name).name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_get(url))
    return commit


def _rows(path: Path) -> Rows:
    rows: Rows = pq.read_table(path).to_pylist()
    return rows


def _write_jsonl(rows: Rows, path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def convert_telco_dpr(raw: Path, out: Path, _spec: dict[str, Any]) -> dict[str, Any]:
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


def _document(spec: str, version: str, files: list[str], result: specdoc.Parsed) -> dict[str, Any]:
    """Summary of one parsed specification document for ``source.json``."""
    parsed = result.clauses
    return {
        "spec": spec,
        "version": version,
        "files": files,
        "sha256": {
            c["source"]["file"]: c["source"]["sha256"] for c in parsed if "sha256" in c["source"]
        },
        "parser": parsed[0]["parser"] if parsed else None,
        "table_records": len(result.tables),
        "unbound_table_captions": result.unbound_captions,
        "clauses": len(parsed),
        "empty_clauses": sum(1 for c in parsed if not c["text"]),
        "repeated_numbers": sum(1 for c in parsed if "~" in c["clause"]),
        "tables": sum(c["tables"] for c in parsed),
        "characters": sum(len(c["text"]) for c in parsed),
    }


def convert_gsma_3gpp(raw: Path, out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    """GSMA/3GPP mirror: parse each ``raw.md`` labelled ``<spec>@<version>`` into clauses
    (``corpus.jsonl``) and tables (``tables.jsonl``)."""
    clauses: Rows = []
    records: Rows = []
    documents: Rows = []
    for address, path in spec["files"].items():
        number, version = address.split("@")
        text = (raw / path).read_text(encoding="utf-8")
        result = specdoc.parse_markdown(text, number, version, path)
        clauses += result.clauses
        records += result.tables
        documents.append(_document(number, version, [path], result))
    _write_jsonl(clauses, out / "corpus.jsonl")
    _write_jsonl(records, out / "tables.jsonl")
    return {"documents": documents, "clauses": len(clauses), "tables": len(records)}


CONVERTERS: dict[str, Callable[[Path, Path, dict[str, Any]], dict[str, Any]]] = {
    "telco_dpr": convert_telco_dpr,
    "gsma_3gpp": convert_gsma_3gpp,
}


def _fetch_huggingface(spec: dict[str, Any], out: Path) -> dict[str, Any]:
    commit = download(spec["base_url"], spec["repo"], spec["revision"], spec["files"], out / "raw")
    counts = CONVERTERS[spec["converter"]](out / "raw", out, spec)
    return {"repo": spec["repo"], "revision": spec["revision"], "commit": commit, **counts}


VERSION_DIGITS = string.digits + string.ascii_lowercase


def tgpp_url(base_url: str, spec: str, version: str) -> str:
    """Archive URL of one specification version, e.g. 24.501 at 15.7.0 -> 24501-f70.zip."""
    code = "".join(VERSION_DIGITS[int(part)] for part in version.split("."))
    series = spec.split(".")[0]
    return f"{base_url}/{series}_series/{spec}/{spec.replace('.', '')}-{code}.zip"


def _fetch_tgpp(spec: dict[str, Any], out: Path) -> dict[str, Any]:
    """Parse each version's ``.docx`` from the 3GPP archive. A version the archive has only as
    ``.doc`` is parsed from the file listed for it under ``mirror`` (GSMA/3GPP): the mirror's
    original ``.docx`` where it has one, its Markdown ``raw.md`` only where no ``.docx`` exists."""
    (out / "raw").mkdir(parents=True, exist_ok=True)
    mirror: dict[str, Any] = spec.get("mirror") or {"files": {}}
    if mirror["files"]:
        args = (mirror["base_url"], mirror["repo"], mirror["revision"], mirror["files"])
        download(*args, out / "raw" / "mirror")
    clauses: Rows = []
    records: Rows = []
    documents: Rows = []
    for number, versions in spec["specs"].items():
        for version in versions:
            url = tgpp_url(spec["base_url"], number, version)
            payload = _get(url)
            (out / "raw" / url.rsplit("/", 1)[1]).write_bytes(payload)
            archive = zipfile.ZipFile(io.BytesIO(payload))
            names = archive.namelist()
            members = sorted(n for n in names if n.lower().endswith(".docx"))
            files = {m: io.BytesIO(archive.read(m)) for m in members}
            origin = url
            fallback = mirror["files"].get(f"{number}@{version}")
            if not members and fallback:
                files = {fallback: io.BytesIO((out / "raw" / "mirror" / fallback).read_bytes())}
                origin = f"{mirror['repo']}@{mirror['revision']}"
            result = specdoc.Parsed([], [], [])
            audits = {}
            for name, data in files.items():
                if name.endswith(".md"):
                    one = specdoc.parse_markdown(data.read().decode("utf-8"), number, version, name)
                else:
                    one = specdoc.parse(data, number, version, name)
                    audits[name] = specdoc.audit(io.BytesIO(data.getvalue()))
                result = specdoc.Parsed(*(a + b for a, b in zip(result, one, strict=True)))
            clauses += result.clauses
            records += result.tables
            documents.append(
                _document(number, version, list(files), result)
                | {
                    "origin": origin,
                    "other_files": sorted(set(names) - set(files)),
                    "audit": audits,
                }
            )
    _write_jsonl(clauses, out / "corpus.jsonl")
    _write_jsonl(records, out / "tables.jsonl")
    return {"documents": documents, "clauses": len(clauses), "tables": len(records)}


FETCHERS: dict[str, Callable[[dict[str, Any], Path], dict[str, Any]]] = {
    "huggingface": _fetch_huggingface,
    "tgpp": _fetch_tgpp,
}


def fetch(name: str, spec: dict[str, Any], data_root: Path) -> dict[str, Any]:
    out = data_root / name
    record = {"kind": spec["kind"], **FETCHERS[spec["kind"]](spec, out)}
    (out / "source.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record
