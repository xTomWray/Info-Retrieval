"""Test collections in BEIR layout and runs in TREC format.

A collection directory holds ``corpus.jsonl`` and ``queries.jsonl`` (one JSON
object per line with ``_id``, ``text`` and other fields) and ``qrels.tsv`` (query id,
document id, relevance grade, tab-separated, no header) for the test split, plus
``qrels_<split>.tsv`` for any other split.
"""

import json
from pathlib import Path

Run = dict[str, dict[str, float]]
Qrels = dict[str, dict[str, int]]


def read_jsonl_texts(path: Path, fields: list[str]) -> dict[str, str]:
    """One text per row: the non-empty values of ``fields``, in order, joined by newlines."""
    texts: dict[str, str] = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                row = json.loads(line)
                values = (str(row.get(field) or "").strip() for field in fields)
                texts[str(row["_id"])] = "\n".join(v for v in values if v)
    return texts


def read_qrels(path: Path) -> Qrels:
    qrels: Qrels = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                qid, doc_id, grade = line.rstrip("\n").split("\t")
                qrels.setdefault(qid, {})[doc_id] = int(grade)
    return qrels


def write_run(run: Run, path: Path, tag: str) -> None:
    """Write a TREC run file; ties are broken by document id so output is stable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for qid in sorted(run):
            ranked = sorted(run[qid].items(), key=lambda item: (-item[1], item[0]))
            for rank, (doc_id, score) in enumerate(ranked, start=1):
                handle.write(f"{qid} Q0 {doc_id} {rank} {score:.6f} {tag}\n")


def read_run(path: Path) -> Run:
    run: Run = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                qid, _, doc_id, _, score, _ = line.split()
                run.setdefault(qid, {})[doc_id] = float(score)
    return run
