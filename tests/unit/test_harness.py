import json
import shutil
from pathlib import Path

import pytest

from info_retrieval import cli, collection, hashing

TOY = Path(__file__).parents[1] / "fixtures" / "toy"


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shutil.copytree(TOY, tmp_path / "data")
    (tmp_path / "experiments").mkdir()
    (tmp_path / "experiments" / "toy.yaml").write_text(
        "id: toy\nstatus: ready\nhypothesis: runs\ndecision_rule: none\n"
    )
    (tmp_path / "experiments" / "later.yaml").write_text(
        "id: later\nstatus: planned\ndecision_rule: beat the baseline\n"
    )
    (tmp_path / "params.yaml").write_text(
        "runs:\n  toy:\n    data: data\n    k: 3\n"
        "    bm25: {k1: 1.5, b: 0.75, method: lucene, stopwords: en}\n"
        "    measures: [RR@10, Success@1]\n"
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_manifest_detects_changes(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("one")
    manifest = hashing.build_manifest(tmp_path)
    assert hashing.verify_manifest(tmp_path, manifest) == []
    (tmp_path / "a.txt").write_text("two")
    (tmp_path / "b.txt").write_text("new")
    assert hashing.verify_manifest(tmp_path, manifest) == ["changed: a.txt", "unexpected: b.txt"]


def test_sha256_json_ignores_key_order() -> None:
    assert hashing.sha256_json({"a": 1, "b": 2}) == hashing.sha256_json({"b": 2, "a": 1})


def test_run_file_round_trip_and_tie_order(tmp_path: Path) -> None:
    run = {"q1": {"b": 1.0, "a": 1.0, "c": 2.0}}
    collection.write_run(run, tmp_path / "run.trec", tag="t")
    lines = (tmp_path / "run.trec").read_text().splitlines()
    assert [line.split()[2] for line in lines] == ["c", "a", "b"]
    assert collection.read_run(tmp_path / "run.trec") == run


def test_pipeline_end_to_end(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for command in ("manifest", "retrieve", "evaluate"):
        cli.main([command, "toy"])
    out = workdir / "results" / "toy"
    metrics = json.loads((out / "metrics.json").read_text())
    assert metrics == {"RR@10": 1.0, "Success@1": 1.0}
    assert len((out / "per_query.jsonl").read_text().splitlines()) == 6
    assert "manifest sha256" in (out / "metadata.yaml").read_text()
    first = (out / "run.trec").read_bytes()
    cli.main(["retrieve", "toy"])
    assert (out / "run.trec").read_bytes() == first
    assert len(capsys.readouterr().out.splitlines()) == 4


@pytest.mark.usefixtures("workdir")
def test_status_lists_registered_and_runnable() -> None:
    rows = {row[0]: row for row in cli.status_rows()}
    assert rows["toy"][1:3] == ("ready", "not run")
    assert rows["later"][1:] == ("planned", "no pipeline", "beat the baseline")
    for command in ("manifest", "retrieve", "evaluate"):
        cli.main([command, "toy"])
    assert "RR@10=1.0000" in {row[0]: row for row in cli.status_rows()}["toy"][3]


@pytest.mark.usefixtures("workdir")
def test_unknown_run_is_rejected() -> None:
    with pytest.raises(SystemExit, match="unknown run"):
        cli.main(["manifest", "missing"])


def test_fetch_and_convert_telco_dpr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    from info_retrieval import sources

    api = tmp_path / "remote" / "api" / "datasets" / "org" / "repo" / "revision"
    api.mkdir(parents=True)
    (api / "main").write_text('{"sha": "abc123"}')
    remote = tmp_path / "remote" / "datasets" / "org" / "repo" / "resolve" / "abc123"
    tables = {
        "corpus/corpus-00000-of-00001.parquet": [
            {"id": "d1", "text": "alpha", "Section_name": "1", "Table": None, "Table_summary": None}
        ],
        "corpus/extended-00000-of-00001.parquet": [
            {"id": "d2", "text": "", "Section_name": "2", "Table": "|a|", "Table_summary": "sum"}
        ],
        "queries/queries-00000-of-00001.parquet": [
            {"id": "q1", "question": "what is alpha", "answer": "a"},
            {"id": "q2", "question": "train only", "answer": "b"},
        ],
        "relevant_docs/test-00000-of-00001.parquet": [{"query_id": "q1", "corpus_id": "d1"}],
    }
    for name, rows in tables.items():
        (remote / name).parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.Table.from_pylist(rows), remote / name)
    spec = {
        "kind": "huggingface",
        "base_url": (tmp_path / "remote").as_uri(),
        "repo": "org/repo",
        "revision": "main",
        "converter": "telco_dpr",
        "files": list(tables),
    }
    monkeypatch.chdir(tmp_path)
    (tmp_path / "params.yaml").write_text(json.dumps({"sources": {"src": spec}, "runs": {}}))
    cli.main(["fetch", "src"])
    out = tmp_path / "data" / "src"
    record = json.loads((out / "source.json").read_text())
    assert record["commit"] == "abc123"
    assert sources.resolve_commit(spec["base_url"], "org/repo", "gone") == "gone"
    assert record["documents"] == 2 and record["queries"] == 1 and record["text_fallbacks"] == 1
    assert collection.read_jsonl_texts(out / "corpus.jsonl") == {"d1": "alpha", "d2": "sum"}
    assert collection.read_qrels(out / "qrels.tsv") == {"q1": {"d1": 1}}
    assert json.loads((tmp_path / "results/sources/src.json").read_text())["commit"] == "abc123"


def test_bm25_breaks_ties_at_the_cutoff_by_document_id() -> None:
    from info_retrieval import bm25

    corpus = {f"d{i}": "timer expiry handling" for i in (5, 3, 9, 1, 7)} | {"d0": "unrelated"}
    run = bm25.retrieve(
        corpus, {"q": "timer expiry"}, k=2, k1=1.5, b=0.75, method="lucene", stopwords="en"
    )
    assert list(run["q"]) == ["d1", "d3"]


def _spec_docx(path: Path) -> None:
    from docx import Document

    doc = Document()
    doc.add_paragraph("Cover page text that belongs to no clause")
    doc.add_heading("Foreword", level=1)
    doc.add_paragraph("This Technical Specification has been produced by 3GPP.")
    doc.add_heading("5\tProcedures", level=1)
    doc.add_heading("5.1\tRegistration", level=2)
    doc.add_paragraph("The UE shall start timer T3510.")
    table = doc.add_table(rows=2, cols=2)
    for cell, value in zip(table._cells, ["Timer", "Value", "T3510", "15s"], strict=True):
        cell.text = value
    doc.add_heading("5.1\tRegistration", level=2)
    doc.add_heading("Annex A (informative):\nExamples", level=8)
    doc.add_heading("A.1\tExample flow", level=1)
    doc.add_paragraph("An example.")
    doc.save(str(path))


def test_specdoc_parses_clauses_tables_and_paths(tmp_path: Path) -> None:
    from info_retrieval import specdoc

    _spec_docx(tmp_path / "spec.docx")
    clauses = {c["clause"]: c for c in specdoc.parse(tmp_path / "spec.docx", "24.501", "15.7.0")}
    assert list(clauses) == ["foreword", "5", "5.1", "5.1~2", "A", "A.1"]
    first = clauses["5.1"]
    assert first["_id"] == "24.501@15.7.0#5.1" and first["release"] == 15
    assert first["path"] == ["Procedures", "Registration"]
    assert first["text"] == "The UE shall start timer T3510.\n| Timer | Value |\n| T3510 | 15s |"
    assert first["tables"] == 1 and clauses["5"]["text"] == ""
    assert clauses["A.1"]["path"] == ["Annex A (informative): Examples", "Example flow"]


def test_fetch_tgpp_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import zipfile

    from info_retrieval import sources

    assert sources.tgpp_url("b", "24.501", "17.18.1") == "b/24_series/24.501/24501-hi1.zip"
    folder = tmp_path / "remote" / "24_series" / "24.501"
    folder.mkdir(parents=True)
    _spec_docx(tmp_path / "24501-f70.docx")
    with zipfile.ZipFile(folder / "24501-f70.zip", "w") as archive:
        archive.write(tmp_path / "24501-f70.docx", "24501-f70.docx")
        archive.writestr("notes.txt", "x")
    spec = {
        "kind": "tgpp",
        "base_url": (tmp_path / "remote").as_uri(),
        "specs": {"24.501": ["15.7.0"]},
    }
    monkeypatch.chdir(tmp_path)
    (tmp_path / "params.yaml").write_text(json.dumps({"sources": {"nas": spec}, "runs": {}}))
    cli.main(["fetch", "nas"])
    record = json.loads((tmp_path / "results/sources/nas.json").read_text())
    assert record["clauses"] == 6 and len(record["manifest sha256"]) == 64
    assert record["documents"][0] == {
        "spec": "24.501",
        "version": "15.7.0",
        "files": ["24501-f70.docx"],
        "other_files": ["notes.txt"],
        "clauses": 6,
        "empty_clauses": 3,
        "repeated_numbers": 1,
        "tables": 1,
        "characters": 131,
    }
    assert "24.501@15.7.0#A.1" in collection.read_jsonl_texts(tmp_path / "data/nas/corpus.jsonl")
