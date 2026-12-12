"""Download pinned source data and convert it to the collection layout.

Each source in params.yaml has a ``kind``: ``huggingface`` (a dataset repository, a
revision and a converter) or ``tgpp`` (3GPP specifications at explicit versions, parsed
into clauses). What was fetched is written to ``source.json`` next to the data.

``files`` of a ``huggingface`` source is a list (each file is stored by its name) or a
mapping from a label to a path (each file is stored at its path; the converter reads the
labels). Only the named files are downloaded, never the whole repository.
"""

import email.utils
import hashlib
import io
import json
import re
import string
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import yaml

from info_retrieval import hashing, layout, specdoc

Rows = list[dict[str, Any]]


USER_AGENT = "info-retrieval/0.1 (research; https://github.com/xTomWray/Info-Retrieval)"
LOCK = Path("sources.lock.json")
ATTEMPTS, BACKOFF, MAX_WAIT, TIMEOUT = 5, 2.0, 120.0, 120
SLEEP = time.sleep  # replaced in tests


def _wait(error: Exception, attempt: int) -> float | None:
    """Seconds to wait before retrying, or None if ``error`` is not worth a retry: retry on
    HTTP 429 and 5xx (honouring Retry-After) and on timeouts or refused connections."""
    if isinstance(error, urllib.error.HTTPError):
        if error.code != 429 and error.code < 500:
            return None
        after = error.headers.get("Retry-After") if error.headers else None
        if after and after.strip().isdigit():
            return min(float(after), MAX_WAIT)
        if after and (when := email.utils.parsedate_to_datetime(after)):
            return float(min(max(when.timestamp() - time.time(), 0.0), MAX_WAIT))
    elif isinstance(error, urllib.error.URLError) and not isinstance(
        error.reason, TimeoutError | ConnectionError
    ):
        return None
    return float(min(BACKOFF * 2**attempt, MAX_WAIT))


def _get(url: str) -> bytes:
    """Read a URL built from tracked parameters, retrying transient failures (``_wait``) at
    most ``ATTEMPTS`` times. Some servers refuse the default agent."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    for attempt in range(ATTEMPTS):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
                payload: bytes = response.read()
            return payload
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            wait = _wait(error, attempt)
            if wait is None or attempt == ATTEMPTS - 1:
                raise
            SLEEP(wait)
    raise AssertionError("unreachable")


def resolve_commit(base_url: str, repo: str, revision: str) -> str:
    """The full commit hash a revision names. A full hash is returned as is; anything else
    must resolve through the hub, or the fetch fails."""
    if re.fullmatch(r"[0-9a-f]{40}", revision):
        return revision
    url = f"{base_url}/api/datasets/{repo}/revision/{revision}"
    sha = str(json.loads(_get(url))["sha"])
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError(f"{repo}@{revision} resolved to {sha!r}, not a commit hash")
    return sha


def _store(payload: bytes, target: Path, raw: Path, seen: dict[str, str]) -> bytes:
    """Write a downloaded file under ``raw`` and record its sha256 by its path there."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    seen[target.relative_to(raw).as_posix()] = hashlib.sha256(payload).hexdigest()
    return payload


def download(
    base_url: str,
    repo: str,
    revision: str,
    files: list[str] | dict[str, str],
    dest: Path,
    seen: dict[str, str],
    raw: Path,
) -> str:
    """Fetch ``files`` into ``dest`` at one resolved commit and return that commit.

    A list is stored flat by file name; the paths of a mapping are kept below ``dest``.
    """
    commit = resolve_commit(base_url, repo, revision)
    for name in files.values() if isinstance(files, dict) else files:
        url = f"{base_url}/datasets/{repo}/resolve/{commit}/{name}"
        target = dest / (name if isinstance(files, dict) else Path(name).name)
        _store(_get(url), target, raw, seen)
    return commit


def verify(name: str, seen: dict[str, str], lock: dict[str, dict[str, str]]) -> None:
    """Fail unless every downloaded file of source ``name`` has the sha256 recorded for it in
    ``sources.lock.json``. Recording is deliberate: ``ir lock-hashes <source>``."""
    expected = lock.get(name, {})
    problems = [
        f"  {path}: expected {expected.get(path, 'nothing recorded')}, got {sha}"
        for path, sha in sorted(seen.items())
        if expected.get(path) != sha
    ]
    problems += [
        f"  {path}: recorded but not downloaded" for path in sorted(set(expected) - set(seen))
    ]
    if problems:
        raise SystemExit(
            f"{name}: downloads do not match {LOCK}:\n"
            + "\n".join(problems)
            + f"\nIf the change is intended, run `ir lock-hashes {name}` and commit {LOCK}."
        )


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


def _fetch_huggingface(spec: dict[str, Any], out: Path, seen: dict[str, str]) -> dict[str, Any]:
    raw = out / "raw"
    commit = download(
        spec["base_url"], spec["repo"], spec["revision"], spec["files"], raw, seen, raw
    )
    counts = CONVERTERS[spec["converter"]](raw, out, spec)
    return {"repo": spec["repo"], "revision": spec["revision"], "commit": commit, **counts}


VERSION_DIGITS = string.digits + string.ascii_lowercase


def tgpp_url(base_url: str, spec: str, version: str) -> str:
    """Archive URL of one specification version, e.g. 24.501 at 15.7.0 -> 24501-f70.zip."""
    code = "".join(VERSION_DIGITS[int(part)] for part in version.split("."))
    series = spec.split(".")[0]
    return f"{base_url}/{series}_series/{spec}/{spec.replace('.', '')}-{code}.zip"


def _fetch_tgpp(spec: dict[str, Any], out: Path, seen: dict[str, str]) -> dict[str, Any]:
    """Parse each version's ``.docx`` from the 3GPP archive. A version the archive has only as
    ``.doc`` is parsed from the file listed for it under ``mirror`` (GSMA/3GPP): the mirror's
    original ``.docx`` where it has one, its Markdown ``raw.md`` only where no ``.docx`` exists.
    A version with no file to parse, with more than one, or with no clause fails the fetch,
    unless its address is listed under ``allow_empty``."""
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    mirror: dict[str, Any] = spec.get("mirror") or {"files": {}}
    if mirror["files"]:
        args = (mirror["base_url"], mirror["repo"], mirror["revision"], mirror["files"])
        download(*args, raw / "mirror", seen, raw)
    allowed = set(spec.get("allow_empty", []))
    clauses: Rows = []
    records: Rows = []
    contents: Rows = []
    documents: Rows = []
    for number, versions in spec["specs"].items():
        for version in versions:
            url = tgpp_url(spec["base_url"], number, version)
            payload = _store(_get(url), raw / url.rsplit("/", 1)[1], raw, seen)
            archive = zipfile.ZipFile(io.BytesIO(payload))
            names = archive.namelist()
            members = sorted(n for n in names if n.lower().endswith(".docx"))
            files = {m: io.BytesIO(archive.read(m)) for m in members}
            origin = url
            fallback = mirror["files"].get(f"{number}@{version}")
            if not members and fallback:
                files = {fallback: io.BytesIO((raw / "mirror" / fallback).read_bytes())}
                origin = f"{mirror['repo']}@{mirror['revision']}"
            address = f"{number}@{version}"
            if len(files) != 1 and address not in allowed:
                raise SystemExit(
                    f"{address}: {len(files)} files to parse in {url} ({names}); expected one "
                    "(.doc only needs a `mirror` file; several .docx would repeat clause numbers)"
                )
            result = specdoc.Parsed([], [], [])
            audits = {}
            for name, data in files.items():
                if name.endswith(".md"):
                    one = specdoc.parse_markdown(data.read().decode("utf-8"), number, version, name)
                else:
                    one = specdoc.parse(data, number, version, name)
                    audits[name] = specdoc.audit(io.BytesIO(data.getvalue()))
                    contents += specdoc.toc(io.BytesIO(data.getvalue()), number, version)
                result = specdoc.Parsed(*(a + b for a, b in zip(result, one, strict=True)))
            if not result.clauses and address not in allowed:
                raise SystemExit(f"{address}: no clause parsed from {list(files)}")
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
    _write_jsonl(contents, out / "toc.jsonl")
    return {"documents": documents, "clauses": len(clauses), "tables": len(records)}


FETCHERS: dict[str, Callable[[dict[str, Any], Path, dict[str, str]], dict[str, Any]]] = {
    "huggingface": _fetch_huggingface,
    "tgpp": _fetch_tgpp,
}


def _lock() -> dict[str, dict[str, str]]:
    found: dict[str, dict[str, str]] = json.loads(LOCK.read_text()) if LOCK.exists() else {}
    return found


def fetch(name: str, spec: dict[str, Any], data_root: Path) -> dict[str, Any]:
    """Download and convert one source; fail if a download differs from ``sources.lock.json``."""
    out = data_root / name
    seen: dict[str, str] = {}
    record = {"kind": spec["kind"], **FETCHERS[spec["kind"]](spec, out, seen), "sha256": seen}
    verify(name, seen, _lock())
    (out / "source.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record


def lock_hashes(name: str, data_root: Path) -> dict[str, str]:
    """Record in ``sources.lock.json`` the sha256 of every file already downloaded for source
    ``name`` (``data/<name>/raw``): the deliberate step after a reviewed upstream change."""
    raw = data_root / name / "raw"
    found = {
        p.relative_to(raw).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(raw.rglob("*"))
        if p.is_file()
    }
    LOCK.write_text(json.dumps({**_lock(), name: found}, indent=2, sort_keys=True) + "\n")
    return found


def fetch_stage(name: str) -> None:
    spec = yaml.safe_load(layout.PARAMS.read_text(encoding="utf-8"))["sources"][name]
    record = fetch(name, spec, Path("data"))
    record["manifest sha256"] = hashing.sha256_json(hashing.build_manifest(Path("data") / name))
    layout.write_json(layout.RESULTS / "sources" / f"{name}.json", record)
    print(f"{name}: {source_line(record)}")


def source_line(record: dict[str, Any]) -> str:
    if isinstance(record["documents"], list):
        return f"{len(record['documents'])} documents, {record['clauses']} clauses"
    commit = record["commit"][:12]
    return f"{record['documents']} documents, {record['queries']} queries, commit {commit}"


def lock_hashes_stage(name: str) -> None:
    """Record the sha256 of the files already downloaded for a source in lock.json."""
    found = lock_hashes(name, Path("data"))
    print(f"{name}: {len(found)} files recorded in {LOCK}")
