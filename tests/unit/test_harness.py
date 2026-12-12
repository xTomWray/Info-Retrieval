import json
import shutil
import urllib.error
from pathlib import Path

import pytest

from info_retrieval import checks, cli, collection, hashing, layout

TOY = Path(__file__).parents[1] / "fixtures" / "toy"


def _fetch_locked(name: str) -> None:
    """Fetch a source the way a first fetch is reviewed: it fails while no hash is recorded,
    the hashes are recorded with ``ir lock-hashes``, and the fetch then passes."""
    with pytest.raises(SystemExit, match="nothing recorded"):
        cli.main(["fetch", name])
    cli.main(["lock-hashes", name])
    cli.main(["fetch", name])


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
        "runs:\n  toy:\n    data: data\n    k: 3\n    fields: [title, text]\n"
        "    bm25: {k1: 1.5, b: 0.75, method: lucene, stopwords: en, stemmer: null}\n"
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
    assert metrics == {"test": {"RR@10": 1.0, "Success@1": 1.0}}
    rows = [json.loads(line) for line in (out / "per_query.jsonl").read_text().splitlines()]
    assert len(rows) == 6 and {row["split"] for row in rows} == {"test"}
    assert "manifest sha256" in (out / "metadata.yaml").read_text()
    first = (out / "run.trec").read_bytes()
    cli.main(["retrieve", "toy"])
    assert (out / "run.trec").read_bytes() == first
    assert len(capsys.readouterr().out.splitlines()) == 4


def test_evaluate_scores_every_split(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (workdir / "data" / "qrels_train.tsv").write_text("q1\td1\t1\n")
    for command in ("manifest", "retrieve", "evaluate"):
        cli.main([command, "toy"])
    metrics = json.loads((workdir / "results" / "toy" / "metrics.json").read_text())
    assert list(metrics) == ["test", "train"]
    assert metrics["test"]["Success@1"] == 1.0 and metrics["train"]["Success@1"] == 0.0
    per_query = (workdir / "results" / "toy" / "per_query.jsonl").read_text().splitlines()
    assert sum('"split": "train"' in line for line in per_query) == 2
    assert capsys.readouterr().out.splitlines()[-1].startswith("toy train: ")


def test_read_jsonl_texts_joins_non_empty_fields_in_order(tmp_path: Path) -> None:
    path = tmp_path / "c.jsonl"
    path.write_text('{"_id": 1, "text": " body ", "section": "Head", "table": ""}\n\n')
    assert collection.read_jsonl_texts(path, ["section", "text"]) == {"1": "Head\nbody"}
    assert collection.read_jsonl_texts(path, ["table", "missing"]) == {"1": ""}


def test_status_lists_registered_and_runnable(workdir: Path) -> None:
    params = (workdir / "params.yaml").read_text()
    (workdir / "params.yaml").write_text(params + params.split("\n", 1)[1].replace("toy", "toy__v"))
    rows = {row[0]: row for row in cli.status_rows()}
    assert rows["toy"][1:3] == ("ready", "not run")
    assert rows["toy__v"][1:3] == ("ready", "not run")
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
    (api / "main").write_text('{"sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}')
    (api / "short").write_text('{"sha": "abc123"}')
    remote = (
        tmp_path
        / "remote"
        / "datasets"
        / "org"
        / "repo"
        / "resolve"
        / "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    )
    tables = {
        "corpus/corpus-00000-of-00001.parquet": [
            {
                "id": "d1",
                "text": "alpha ",
                "Section_name": "1",
                "Table": None,
                "Table_summary": None,
            }
        ],
        "corpus/extended-00000-of-00001.parquet": [
            {"id": "d2", "text": None, "Section_name": "2", "Table": "|a|", "Table_summary": "sum"}
        ],
        "queries/queries-00000-of-00001.parquet": [
            {"id": "q1", "question": "what is alpha", "answer": "a"},
            {"id": "q2", "question": "train only", "answer": "b"},
        ],
        "relevant_docs/test-00000-of-00001.parquet": [{"query_id": "q1", "corpus_id": "d1"}],
        "relevant_docs/train-00000-of-00001.parquet": [
            {"query_id": "q2", "corpus_id": "d2"},
            {"query_id": "q2", "corpus_id": "d1"},
        ],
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
    _fetch_locked("src")
    out = tmp_path / "data" / "src"
    record = json.loads((out / "source.json").read_text())
    assert (
        record["commit"] == "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        and len(record["sha256"]) == 5
    )
    with pytest.raises(urllib.error.URLError):
        sources.resolve_commit(spec["base_url"], "org/repo", "gone")
    with pytest.raises(ValueError, match="not a commit hash"):
        sources.resolve_commit(spec["base_url"], "org/repo", "short")
    assert (
        sources.resolve_commit("unused", "org/repo", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
        == "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    )
    assert {k: v for k, v in record.items() if isinstance(v, int)} == {
        "documents": 2,
        "empty_text": 1,
        "table_summaries": 1,
        "queries": 2,
        "test_qrels": 1,
        "test_queries": 1,
        "train_qrels": 2,
        "train_queries": 1,
    }
    texts = collection.read_jsonl_texts(out / "corpus.jsonl", ["section", "text", "table"])
    assert texts == {"d1": "1\nalpha", "d2": "2\n|a|"}
    assert collection.read_jsonl_texts(out / "queries.jsonl", ["text"])["q2"] == "train only"
    assert collection.read_qrels(out / "qrels.tsv") == {"q1": {"d1": 1}}
    assert collection.read_qrels(out / "qrels_train.tsv") == {"q2": {"d1": 1, "d2": 1}}
    assert (
        json.loads((tmp_path / "results/sources/src.json").read_text())["commit"]
        == "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    )


def test_bm25_breaks_ties_at_the_cutoff_by_document_id() -> None:
    from info_retrieval import bm25

    corpus = {f"d{i}": "timer expiry handling" for i in (5, 3, 9, 1, 7)} | {"d0": "unrelated"}
    run = bm25.retrieve(
        corpus, {"q": "timer expiry"}, k=2, k1=1.5, b=0.75, method="lucene", stopwords="en"
    )
    assert list(run["q"]) == ["d1", "d3"]


def test_bm25_stemmer_matches_inflected_forms() -> None:
    from info_retrieval import bm25

    corpus = {"d1": "the timer expires", "d2": "an unrelated passage"}
    args = {"k": 1, "k1": 1.5, "b": 0.75, "method": "lucene", "stopwords": "en"}
    stemmed = bm25.retrieve(corpus, {"q": "expiring timers"}, stemmer="english", **args)
    assert list(stemmed["q"]) == ["d1"] and stemmed["q"]["d1"] > 0
    assert bm25.retrieve(corpus, {"q": "expiring timers"}, stemmer=None, **args)["q"]["d1"] == 0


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
    clauses = {
        c["clause"]: c for c in specdoc.parse(tmp_path / "spec.docx", "24.501", "15.7.0").clauses
    }
    assert list(clauses) == ["foreword", "5", "5.1", "5.1~2", "A", "A.1"]
    first = clauses["5.1"]
    assert first["_id"] == "24.501@15.7.0#5.1" and first["release"] == 15
    assert first["path"] == ["Procedures", "Registration"]
    assert first["text"] == (
        "The UE shall start timer T3510.\n[24.501@15.7.0#5.1/table~1]\n"
        "Uncaptioned table in 24.501@15.7.0#5.1\n| Timer | Value |\n| T3510 | 15s |"
    )
    assert first["table_ids"] == ["24.501@15.7.0#5.1/table~1"]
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
    _fetch_locked("nas")
    record = json.loads((tmp_path / "results/sources/nas.json").read_text())
    assert record["clauses"] == 6 and len(record["manifest sha256"]) == 64
    document = record["documents"][0]
    assert document.pop("origin").endswith("24_series/24.501/24501-f70.zip")
    styles = document.pop("audit")["24501-f70.docx"]["styles"]
    assert styles["Heading 2 (outline 1)"] == 2
    assert len(document.pop("sha256")["24501-f70.docx"]) == 64
    assert document == {
        "table_records": 1,
        "unbound_table_captions": [],
        "spec": "24.501",
        "version": "15.7.0",
        "files": ["24501-f70.docx"],
        "parser": "docx",
        "other_files": ["notes.txt"],
        "clauses": 6,
        "empty_clauses": 3,
        "repeated_numbers": 1,
        "tables": 1,
        "characters": 198,
    }
    corpus = collection.read_jsonl_texts(tmp_path / "data/nas/corpus.jsonl", ["text"])
    assert "24.501@15.7.0#A.1" in corpus


SPEC_MD = """# Contents

| 5 Procedures..... | 12 |
|---|---|

---

## Foreword

This Technical Specification has been produced by 3GPP.

## 5 Procedures

### 5.1 Registration

The UE shall start timer T<sub>3510</sub>.

| Timer | Value |
|-------|-------|
| T3510 | 15s<br>(default) |
|       |       |

### 5.1 Registration

![](abc_img.jpg)

## Annex A (informative): **Examples**

### A.1 Example flow

- An \\*example\\* &amp; more.

### 5.2

# --- 6 Ruled heading
"""


def test_specdoc_parses_gsma_markdown() -> None:
    from info_retrieval import specdoc

    clauses = {c["clause"]: c for c in specdoc.parse_markdown(SPEC_MD, "24.501", "15.7.0").clauses}
    assert list(clauses) == ["contents", "foreword", "5", "5.1", "5.1~2", "A", "A.1", "5.2", "6"]
    first = clauses["5.1"]
    assert first["parser"] == "gsma_md" and first["path"] == ["Procedures", "Registration"]
    parsed = specdoc.parse_markdown(SPEC_MD, "24.501", "15.7.0", "Rel-15/raw.md")
    lines = SPEC_MD.splitlines()
    clause = next(c for c in parsed.clauses if c["clause"] == "5.1")
    assert clause["source"] == {"file": "Rel-15/raw.md"}
    start, end = clause["locator"]["lines"]
    assert lines[start - 1] == "### 5.1 Registration" and lines[end].startswith("### 5.1")
    table = next(t for t in parsed.tables if t["clause"].endswith("#5.1"))
    first_line, last_line = table["locator"]["lines"]
    assert lines[first_line - 1].startswith("| Timer") and lines[last_line - 1].startswith("|  ")
    assert table["spans_known"] is False and table["cells"][2]["text"] == "T3510"
    assert first["text"] == (
        "The UE shall start timer T3510.\n[24.501@15.7.0#5.1/table~1]\n"
        "Uncaptioned table in 24.501@15.7.0#5.1\n| Timer | Value |\n"
        "| T3510 | 15s (default) |\n|  |  |"
    )
    assert first["tables"] == 1 and clauses["contents"]["tables"] == 1
    assert clauses["5.1~2"]["text"] == "" and clauses["5.2"]["title"] == ""
    assert clauses["A"]["title"] == "Annex A (informative): Examples"
    assert clauses["A.1"]["text"] == "- An *example* & more."


def test_specdoc_compare_and_sample() -> None:
    from info_retrieval import specdoc

    def clause(number: str, title: str, text: str, tables: int = 0) -> dict[str, object]:
        address = f"24.501@15.7.0#{number}"
        return {"_id": address, "clause": number, "title": title, "text": text, "tables": tables}

    ours = [
        clause("foreword", "Foreword", "x"),
        clause("5", "Procedures", ""),
        clause("5.1", "Registration", "a" * 100, 1),
        clause("5.10", "Timers", "b" * 50),
        clause("5.9", "Only ours", "c"),
    ]
    theirs = [
        clause("5", "procedures ", ""),
        clause("5.1", "Registration.", "a" * 90),
        clause("5.10", "Timers", "b" * 100),
        clause("5.2", "Only theirs", ""),
        clause("contents", "Contents", ""),
    ]
    result = specdoc.compare(ours, theirs, (0.8, 1.25))
    assert result["clauses"] == {"ours": 5, "theirs": 5}
    assert result["matched"] == 3 and result["matched_share_of_ours"] == 0.75
    assert result["only_ours"]["first"] == [
        {
            "clause": "5.9",
            "title": "Only ours",
            "after": "5.10",
            "other_next": {"clause": "5.2", "title": "Only theirs"},
            "heading_in_other_text": None,
        }
    ]
    assert result["only_theirs"]["first"][0]["after"] == "5.10"
    folded = specdoc.compare(
        [clause("1", "a", "x"), clause("1.1", "Sub", "y")],
        [clause("1", "a", "x\n1.1\tSub\ny")],
        (0.8, 1.25),
    )
    assert folded["only_ours"]["first"][0]["heading_in_other_text"] == "1"
    first = specdoc.compare([clause("2", "b", "")], [clause("1", "a", "")], (0.8, 1.25))
    assert first["only_ours"]["first"][0]["other_next"] == {"clause": "1", "title": "a"}
    assert result["unnumbered"]["ours"] == {"total": 1, "first": ["foreword"]}
    assert result["title_mismatches"]["first"] == [
        {"clause": "5.1", "ours": "Registration", "theirs": "Registration."}
    ]
    ratio = result["length_ratio"]
    assert ratio["distribution"]["min"] == 0.5 and ratio["distribution"]["max"] == 1.1111
    assert ratio["both_empty"] == 1 and ratio["outside_band"] == 1
    assert ratio["within_share"] == 0.6667
    assert result["tables"]["matched_clauses_with_different_count"] == 1
    assert specdoc.compare([], [], (0.8, 1.25))["length_ratio"]["distribution"] == {}
    empty = specdoc.compare([clause("1", "t", "a")], [clause("1", "t", "")], (0.8, 1.25))
    assert (
        empty["length_ratio"]["one_side_empty"] == 1 and empty["length_ratio"]["within_share"] == 0
    )
    one = specdoc.compare(ours[2:3], theirs[1:2], (0.8, 1.25))["length_ratio"]["distribution"]
    assert one["p5"] == one["p95"] == 1.1111
    rows = specdoc.sample(list(zip(ours[1:4], theirs[:3], strict=True)), 2, 10)
    assert len(rows) == 2 and all(len(row["ours"]) <= 10 for row in rows)


def test_markdown_fallback_and_parse_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import zipfile

    remote = tmp_path / "remote"
    folder = remote / "24_series" / "24.501"
    folder.mkdir(parents=True)
    _spec_docx(tmp_path / "24501-f70.docx")
    with zipfile.ZipFile(folder / "24501-f70.zip", "w") as archive:
        archive.write(tmp_path / "24501-f70.docx", "24501-f70.docx")
    with zipfile.ZipFile(folder / "24501-f80.zip", "w") as archive:
        archive.writestr("24501-f80.doc", "binary")
    mirror = (
        remote
        / "datasets"
        / "GSMA"
        / "3GPP"
        / "resolve"
        / "1111111111111111111111111111111111111111"
    )
    for release in ("Rel-15", "Rel-16"):
        (mirror / release).mkdir(parents=True)
        (mirror / release / "raw.md").write_text(SPEC_MD)
    hub = {
        "base_url": remote.as_uri(),
        "repo": "GSMA/3GPP",
        "revision": "1111111111111111111111111111111111111111",
    }
    files = {"24.501@15.7.0": "Rel-15/raw.md", "24.501@15.8.0": "Rel-16/raw.md"}
    nas = {
        "kind": "tgpp",
        "base_url": remote.as_uri(),
        "specs": {"24.501": ["15.7.0", "15.8.0"]},
        "mirror": {**hub, "files": {"24.501@15.8.0": "Rel-16/raw.md"}},
        "table_check": {
            "mirror": "gsma",
            "rule": {"min_reference_share": 0.99},
            "sample": {
                "per_type": 1,
                "rows": 2,
                "chars": 50,
                "include": ["24.501@15.7.0#5.1/table~1"],
            },
        },
    }
    check = {"against": "nas", "min_matched_share": 0.98, "min_within_band_share": 0.95}
    check |= {"ratio_band": [0.8, 1.25], "sample_size": 3, "sample_chars": 20}
    gsma = {"kind": "huggingface", **hub, "converter": "gsma_3gpp", "files": files}
    params = {"sources": {"nas": nas, "gsma": gsma | {"check": check}}, "runs": {}}
    monkeypatch.chdir(tmp_path)
    (tmp_path / "params.yaml").write_text(json.dumps(params))
    _fetch_locked("nas")
    _fetch_locked("gsma")
    documents = json.loads((tmp_path / "results/sources/nas.json").read_text())["documents"]
    assert [(d["parser"], d["clauses"]) for d in documents] == [("docx", 6), ("gsma_md", 9)]
    assert documents[1]["files"] == ["Rel-16/raw.md"]
    gsma_record = json.loads((tmp_path / "results/sources/gsma.json").read_text())
    assert (
        gsma_record["clauses"] == 18
        and gsma_record["commit"] == "1111111111111111111111111111111111111111"
    )
    cli.main(["check-parse", "gsma"])
    report = json.loads((tmp_path / "results/sources/gsma_parse_check.json").read_text())
    assert report["not_compared"] == {"24.501@15.8.0": "no docx parse in nas"}
    result = report["documents"]["24.501@15.7.0"]
    assert result["matched"] == 5 and result["only_theirs"]["first"][0]["clause"] == "5.2"
    assert result["passes"] is False
    sample = (tmp_path / "results/sources/gsma_parse_sample.jsonl").read_text().splitlines()
    assert len(sample) == 3 and json.loads(sample[0])["_id"].startswith("24.501@15.7.0#")
    cli.main(["check-tables", "nas"])
    tables_report = json.loads((tmp_path / "results/sources/nas_table_check.json").read_text())
    doc = tables_report["documents"]["24.501@15.7.0"]
    assert doc["tables_by_kind"] == {"uncaptioned": 1} and doc["references"]["share"] == 1.0
    assert doc["mirror"]["clauses_that_differ"]["total"] == 1
    assert tables_report["documents"]["24.501@15.8.0"]["mirror"]["mirror_continuations"] == 0
    picked = [
        json.loads(x)
        for x in (tmp_path / "results/sources/nas_table_sample.jsonl").read_text().splitlines()
    ]
    assert "24.501@15.7.0#5.1/table~1" in {row["_id"] for row in picked}
    capsys.readouterr()
    cli.cmd_status()
    lines = capsys.readouterr().out.splitlines()
    assert lines[:4] == [
        "source gsma: 2 documents, 18 clauses",
        "parse check gsma_parse_check: 0 of 1 documents pass",
        "source nas: 2 documents, 15 clauses",
        "table check nas_table_check: 2 of 2 documents pass",
    ]


def test_specdoc_reads_3gpp_h6_headings_and_audits(tmp_path: Path) -> None:
    from docx import Document
    from docx.enum.style import WD_STYLE_TYPE
    from docx.oxml import parse_xml

    from info_retrieval import specdoc

    doc = Document()
    doc.styles.add_style("H6", WD_STYLE_TYPE.PARAGRAPH)
    doc.add_heading("5.4.1.2.2\tGeneral", level=5)
    doc.add_paragraph("Parent text.")
    doc.add_paragraph("5.4.1.2.2.1\tInitiation", style="H6")
    doc.add_paragraph("Child text.")
    body = doc.add_paragraph("Shown ")
    namespace = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body._p.append(parse_xml(f"<w:moveFrom {namespace}><w:r><w:t>moved</w:t></w:r></w:moveFrom>"))
    heading = doc.add_heading("5.4.1.2.3\tnot due to ", level=5)
    for xml in (
        "<w:smartTag><w:r><w:t>APN</w:t></w:r></w:smartTag>",
        "<w:r><w:t xml:space='preserve'> based </w:t></w:r>",
        "<w:sdt><w:sdtContent><w:r><w:t>congestion</w:t></w:r></w:sdtContent></w:sdt>",
        "<w:ins><w:r><w:t> control</w:t></w:r></w:ins>",
        "<w:del><w:r><w:delText> removed</w:delText></w:r></w:del>",
    ):
        heading._p.append(parse_xml(xml.replace(">", f" {namespace}>", 1)))
    doc.save(str(tmp_path / "h6.docx"))
    clauses = {
        c["clause"]: c for c in specdoc.parse(tmp_path / "h6.docx", "24.501", "18.13.0").clauses
    }
    assert list(clauses) == ["5.4.1.2.2", "5.4.1.2.2.1", "5.4.1.2.3"]
    assert clauses["5.4.1.2.2"]["text"] == "Parent text."
    assert clauses["5.4.1.2.2.1"]["path"][-1] == "Initiation"
    title = "not due to APN based congestion control"
    assert clauses["5.4.1.2.3"]["title"] == title
    assert clauses["5.4.1.2.2.1"]["text"] == "Child text.\nShown"
    audit = specdoc.audit(tmp_path / "h6.docx")
    assert audit["styles"]["H6 (outline None)"] == 1
    assert audit["skipped_text"] == {"moveFrom": 1}  # moved-from text is not read


def _tables_docx(path: Path) -> None:
    """Caption before a table (gridSpan, vMerge, nested table), a bit-layout figure with its
    caption after it, and an uncaptioned table."""
    from docx import Document
    from docx.enum.style import WD_STYLE_TYPE
    from docx.oxml import parse_xml

    from info_retrieval.tables import W

    W = W[1:-1]
    doc = Document()
    for name in ("TH", "TF", "TAH", "TAL", "TAN"):
        doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    doc.add_heading("9.9.3.13\tEPS update result", level=4)
    doc.add_paragraph("See table 9.9.3.13.1 and table 5.1 of 3GPP TS 24.008.")
    doc.add_paragraph("Table 9.9.3.13.1: EPS update result", style="TH")
    table = doc.add_table(rows=4, cols=3)
    for cell, value in zip(table.rows[0].cells, ["Value", "Meaning", "Note"], strict=True):
        cell.text = value
        cell.paragraphs[0].style = doc.styles["TAH"]
    table.cell(1, 0).text = "0 0 0"
    table.cell(1, 1).merge(table.cell(1, 2)).text = "TA updated"
    merged = table.cell(2, 0).merge(table.cell(3, 0))
    merged.text = "0 0 1"
    table.cell(2, 1).text = "combined"
    table.cell(3, 1).text = "other"
    table.cell(2, 2).add_table(rows=1, cols=2).cell(0, 1).text = "inner"
    namespace = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    rich = table.cell(3, 2)._tc
    rich.remove(rich.find(f"{{{W}}}p"))
    m = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
    wp = 'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"'
    for xml in (
        '<w:p><w:pPr><w:pStyle w:val="TAL"/><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs>'
        '</w:pPr><w:r><w:t xml:space="preserve">2</w:t></w:r>'
        '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>n</w:t></w:r>'
        "<w:r><w:br/><w:t>a\u00a0b</w:t><w:tab/><w:noBreakHyphen/>"
        '<w:sym w:font="Symbol" w:char="F0B3"/></w:r>'
        '<w:r><w:footnoteReference w:id="3"/></w:r>'
        "<w:r><w:rPr><w:strike/></w:rPr><w:t>old</w:t></w:r>"
        "<w:r><w:rPr><w:vanish/></w:rPr><w:t>hid</w:t></w:r>"
        "<w:r><w:rPr><w:b/><w:i/></w:rPr><w:t>BI</w:t></w:r>"
        '<w:r><w:rPr><w:b w:val="0"/></w:rPr><w:t>.</w:t></w:r>'
        '<w:ins w:id="1" w:author="x"><w:r><w:t>new</w:t></w:r></w:ins>'
        '<w:del w:id="2" w:author="x"><w:r><w:delText>gone</w:delText></w:r></w:del></w:p>',
        f'<w:p><w:r><w:drawing><wp:inline {wp}><wp:docPr id="1" name="Picture 1"/>'
        "</wp:inline></w:drawing></w:r>"
        f"<m:oMath {m}><m:r><m:t>x=1</m:t></m:r></m:oMath></w:p>",
        '<w:p><w:pPr><w:pStyle w:val="TAN"/></w:pPr>'
        "<w:r><w:t>NOTE: second paragraph</w:t></w:r></w:p>",
    ):
        rich.append(
            parse_xml(
                xml.replace("<w:p>", f"<w:p {namespace}>", 1).replace(
                    "<w:p><w:pPr>", f"<w:p {namespace}><w:pPr>", 1
                )
            )
        )
    bits = doc.add_table(rows=2, cols=9)
    for k, cell in enumerate(bits.rows[0].cells[:8]):
        cell.text = str(8 - k)
    bits.cell(1, 0).merge(bits.cell(1, 3)).text = "IEI"
    bits.cell(1, 4).text = "0 spare"
    bits.cell(1, 5).merge(bits.cell(1, 7)).text = "EPS update result value"
    bits.cell(1, 8).text = "octet 1"
    doc.add_paragraph("Figure 9.9.3.13.1: EPS update result IE", style="TF")
    doc.add_paragraph("Table 9.9.3.99: caption of a figure drawn as an image", style="TH")
    doc.add_paragraph("")
    doc.add_paragraph("text between")
    loose = doc.add_table(rows=1, cols=1)
    loose.cell(0, 0).text = "loose"
    loose._tbl.tblGrid.append(parse_xml(f'<w:gridCol {namespace} w:w="100"/>'))
    row = loose.rows[0]._tr
    row.insert(0, parse_xml(f'<w:trPr {namespace}><w:gridAfter w:val="1"/></w:trPr>'))
    short = loose.add_row()
    short.cells[0].text = "short row"
    short._tr.remove(short._tr.tc_lst[1])  # one cell, no gridAfter: (2, 2) has no cell
    doc.save(str(path))


def test_tables_are_structured_bound_addressed_and_located(tmp_path: Path) -> None:
    from info_retrieval import specdoc, tables

    _tables_docx(tmp_path / "t.docx")
    parsed = specdoc.parse(tmp_path / "t.docx", "24.301", "18.9.0", "t.docx")
    records = {r["_id"]: r for r in parsed.tables}
    prefix = "24.301@18.9.0#"
    assert list(records) == [
        f"{prefix}table:9.9.3.13.1",
        f"{prefix}table:9.9.3.13.1/r3c3/table~1",
        f"{prefix}figure:9.9.3.13.1",
        f"{prefix}9.9.3.13/table~1",
    ]
    table = records[f"{prefix}table:9.9.3.13.1"]
    assert (table["n_rows"], table["n_cols"], table["header_rows"], table["absent"]) == (
        4,
        3,
        1,
        [],
    )
    spans = {(c["row"], c["col"]): (c["rowspan"], c["colspan"]) for c in table["cells"]}
    assert spans[(2, 2)] == (1, 2) and spans[(3, 1)] == (2, 1) and (4, 1) not in spans
    assert table["locator"] == {
        "block": 3,
        "table_index": 0,
        "caption_block": 2,
        "clause": f"{prefix}9.9.3.13",
    }
    assert table["source"]["file"] == "t.docx" and len(table["source"]["sha256"]) == 64
    nested = records[f"{prefix}table:9.9.3.13.1/r3c3/table~1"]
    assert nested["parent"] == table["_id"] and nested["locator"]["table_index"] == 1
    nested_cell = next(c for c in table["cells"] if (c["row"], c["col"]) == (3, 3))
    assert (
        nested_cell["text"] == "\n[table~1]\n"
    )  # python-docx keeps an empty paragraph on each side
    assert tables.render(table).splitlines()[:3] == [
        "Table 9.9.3.13.1: EPS update result",
        "| Value | Meaning | Note |",
        "| 0 0 0 | TA updated | TA updated |",
    ]
    figure = records[f"{prefix}figure:9.9.3.13.1"]
    assert figure["layout"] == "bits" and figure["locator"]["caption_block"] == 5
    assert tables.render(figure).splitlines()[1] == (
        "octet 1: bits 8–5: IEI; bit 4: 0 spare; bits 3–1: EPS update result value"
    )
    loose = records[f"{prefix}9.9.3.13/table~1"]
    assert loose["kind"] == "uncaptioned" and loose["absent"] == [[1, 2], [2, 2]]
    assert parsed.unbound_captions == [
        {"label": "9.9.3.99", "block": 6, "clause": f"{prefix}9.9.3.13"}
    ]
    clause = parsed.clauses[0]
    assert clause["locator"] == {
        "block": 0,
        "bookmarks": [],
        "blocks": [0, 9],
        "style": "Heading 4",
    }
    assert clause["table_ids"] == list(records) and clause["tables"] == 3
    assert "Figure 9.9.3.13.1: EPS" not in clause["text"].replace(
        "Figure 9.9.3.13.1: EPS update result IE\noctet", ""
    )
    assert [m.group(1) for m in tables.reference_matches(clause["text"])] == ["9.9.3.13.1"]
    external = (
        "table 10.5.118/3GPP TS 24.008, table 11.2.3 defined in 3GPP TS 24.008, "
        "table 11.2.3(see 3GPP TS 24.008), see 3GPP TS 23.501 [8] table 5.7.4-1, "
        "Table 9.11.4.34-1: caption, table 9.11.4.34-2 and table A.1-1."
    )
    assert [m.group(1) for m in tables.reference_matches(external)] == ["9.11.4.34-2", "A.1-1"]
    wanted = [
        (r["locator"]["table_index"], c["row"], c["col"], c["text"])
        for r in parsed.tables
        for c in r["cells"]
    ]  # every cell reads back from the file through its locator
    found = specdoc.table_elements(tmp_path / "t.docx")
    for index, row, col, text in wanted:
        grid = tables._cells(found[index])[0]
        cell = next(c["tc"] for c in grid if (c["row"], c["col"]) == (row, col))
        assert tables.cell_text(tables.cell_content(cell)) == text


def test_table_cells_are_lossless_and_html_round_trips(tmp_path: Path) -> None:
    from info_retrieval import specdoc, tables

    _tables_docx(tmp_path / "t.docx")
    parsed = specdoc.parse(tmp_path / "t.docx", "24.301", "18.9.0", "t.docx")
    table = parsed.tables[0]
    rich = next(c for c in table["cells"] if (c["row"], c["col"]) == (4, 3))
    first, second, third = rich["paragraphs"]
    assert first == {
        "text": "2n\na\u00a0b\t\u2011\uf0b3oldhidBI.new",
        "style": "TAL",
        "marks": [
            [1, 2, "sup"],
            [9, 12, "strike"],
            [12, 15, "hidden"],
            [15, 17, "bold"],
            [15, 17, "italic"],
        ],
        "objects": [
            {"at": 8, "kind": "symbol", "font": "Symbol"},
            {"at": 9, "kind": "footnote", "id": "3"},
        ],
    }
    assert second["objects"] == [
        {"at": 0, "kind": "image", "name": "Picture 1"},
        {"at": 0, "kind": "equation", "text": "x=1"},
    ]
    assert third == {"text": "NOTE: second paragraph", "style": "TAN"}
    children = {r["_id"]: r for r in parsed.tables if r["parent"]}
    elements = specdoc.table_elements(tmp_path / "t.docx")
    for record in parsed.tables:
        html = tables.to_html(record, children)
        back = tables.from_html(html)
        assert back[0] == record and all(r == children[r["_id"]] for r in back[1:])
        tbl = elements[record["locator"]["table_index"]]
        assert tables.round_trip(tbl, record) == []
        seen, kept = tables.source_inventory(tbl), tables.stored_inventory(record)
        assert {k: v for k, v in seen.items() if k not in tables.NOT_STORED} == {
            k: v for k, v in kept.items() if k not in tables.NOT_STORED
        }
    seen = tables.source_inventory(elements[0])
    assert (seen["sup_chars"], seen["footnote"], seen["image"], seen["equation"]) == (1, 1, 1, 1)
    assert (seen["insertions"], seen["deletions"], seen["TAN_paragraphs"]) == (1, 1, 1)
    assert "<sup>n</sup>" in tables.to_html(table, children)
    assert "<b><i>BI</i></b>" in tables.to_html(table, children)
    assert (seen["bold_chars"], seen["italic_chars"]) == (2, 2)
    broken = {**table, "cells": table["cells"][1:]}
    assert tables.round_trip(elements[0], broken) == ["grid", "text"]


def test_table_sample_types() -> None:
    def record(**fields: object) -> dict[str, object]:
        cell = {"header": True, "colspan": 1, "text": "x"}
        base = {"title": "", "parent": None, "layout": "grid", "kind": "table", "n_rows": 2}
        base |= {"header_rows": 1, "parser": "docx"}
        return {**base, "cells": [cell], **fields}

    assert checks._table_type(record(parent="p")) == "nested"
    assert checks._table_type(record(layout="bits")) == "bit_layout"
    assert checks._table_type(record(title="Timers of 5GMM")) == "timer"
    assert checks._table_type(record(title="EMM cause")) == "cause_values"
    iei = [{"header": True, "colspan": 1, "text": "IEI"}]
    assert checks._table_type(record(cells=iei, n_rows=12)) == "message_content"
    wide = [{"header": True, "colspan": 2, "text": "Bits"}]
    assert checks._table_type(record(cells=wide)) == "merged_header"
    assert checks._table_type(record(kind="uncaptioned")) == "uncaptioned"
    assert checks._table_type(record()) == "other"

    def headerless(styles: list[str], n_cols: int = 3, rows: int = 2) -> dict[str, object]:
        cells = [
            {"row": r, "col": 1, "paragraphs": [{"text": "x", "style": styles[r - 1]}]}
            for r in range(1, rows + 1)
        ]
        return {"n_rows": rows, "n_cols": n_cols, "cells": cells}

    assert checks._header_miss(headerless(["TAL"], rows=1)) == "single row"
    assert checks._header_miss(headerless(["TH", "TAL"])) == "caption row (TH) inside the table"
    assert checks._header_miss(headerless(["TAL", "TAH"])) == "TAH only below the first row"
    assert (
        checks._header_miss(headerless(["TAC", "TAC"]))
        == "first row in TAC (header styled as data)"
    )
    assert (
        checks._header_miss(headerless(["TAL", "TAL"], n_cols=2))
        == "two columns, no header style (key-value)"
    )
    assert checks._header_miss(headerless(["TAL", "TAL"])) == "first row in TAL (no header style)"
    assert checks._header_miss(headerless(["Normal", "TAL"])) == "other: Normal"
    assert checks._header_miss(headerless(["", "TAL"])) == "other: no style"
    nested = {"header_rows": 0, "parser": "docx", "parent": None, **headerless(["TAC", "TAL"])}
    assert checks._table_type(nested) == "no header: first row in TAC (header styled as data)"


def test_table_check_and_fidelity_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import zipfile

    folder = tmp_path / "remote" / "24_series" / "24.301"
    folder.mkdir(parents=True)
    _tables_docx(tmp_path / "24301-i90.docx")
    with zipfile.ZipFile(folder / "24301-i90.zip", "w") as archive:
        archive.write(tmp_path / "24301-i90.docx", "24301-i90.docx")
    sample = {"per_type": 2, "rows": 3, "chars": 80, "html_chars": 200, "include": []}
    nas = {
        "kind": "tgpp",
        "base_url": (tmp_path / "remote").as_uri(),
        "specs": {"24.301": ["18.9.0"]},
        "table_check": {"rule": {"min_reference_share": 0.99}, "sample": sample},
    }
    monkeypatch.chdir(tmp_path)
    (tmp_path / "params.yaml").write_text(json.dumps({"sources": {"nas": nas}, "runs": {}}))
    _fetch_locked("nas")
    cli.main(["check-tables", "nas"])
    check = json.loads((tmp_path / "results/sources/nas_table_check.json").read_text())
    doc = check["documents"]["24.301@18.9.0"]
    assert doc["tables_by_kind"] == {"figure": 1, "nested": 1, "table": 1, "uncaptioned": 1}
    assert doc["unbound_table_captions"]["first"][0]["label"] == "9.9.3.99"
    assert doc["binding_failures"]["total"] == 1 and doc["references"]["lenient_share"] == 1.0
    assert doc["passes"] == {
        "captions_bound": False,
        "labels_unique": True,
        "references_resolve": True,
    }
    fidelity = json.loads((tmp_path / "results/sources/nas_table_fidelity.json").read_text())
    one = fidelity["documents"]["24.301@18.9.0"]
    assert (one["tables"], one["round_trip_exact"], one["html_exact"], one["passes"]) == (
        4,
        1.0,
        1.0,
        True,
    )
    assert one["inventory"]["deletions"] == {"source": 1, "stored": 0}
    assert fidelity["header_missing"]["without_header"] == 2
    rows = (tmp_path / "results/sources/nas_table_sample.jsonl").read_text().splitlines()
    assert all(json.loads(row)["html"].startswith("<table id=") for row in rows)
    assert not any("data-record" in json.loads(row)["html"] for row in rows)
    capsys.readouterr()
    cli.cmd_status()
    out = capsys.readouterr().out
    assert "table check nas_table_check: 0 of 1 documents pass" in out
    assert "table fidelity nas_table_fidelity: 1 of 1 documents pass" in out


def test_every_advertised_subcommand_has_a_handler() -> None:
    actions = [a for a in cli.parser()._actions if a.dest == "command"]
    advertised = set(actions[0].choices or {})
    assert advertised == set(cli.COMMANDS) | {"status", "queue", "gpu-resume", "relock"}


def test_get_retries_transient_failures_only(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from info_retrieval import sources

    replies = [(429, {"Retry-After": "3"}), (503, {}), (200, {})]
    seen: list[str] = []

    class Stub(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen.append(self.path)
            code, headers = replies.pop(0) if self.path == "/flaky" else (404, {})
            self.send_response(code)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(b"ok" if code == 200 else b"no")

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    waits: list[float] = []
    monkeypatch.setattr(sources, "SLEEP", waits.append)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        assert sources._get(f"{base}/flaky") == b"ok"
        assert waits == [3.0, 4.0]  # Retry-After honoured, then backoff 2 * 2**1
        with pytest.raises(urllib.error.HTTPError, match="404"):
            sources._get(f"{base}/missing")
        assert seen.count("/missing") == 1  # no retry on a 4xx other than 429
    finally:
        server.shutdown()
    timeout = urllib.error.URLError(TimeoutError())
    assert sources._wait(timeout, 0) == 2.0 and sources._wait(urllib.error.URLError("x"), 0) is None


def test_bm25_raises_when_ties_exceed_the_margin(monkeypatch: pytest.MonkeyPatch) -> None:
    from info_retrieval import bm25

    monkeypatch.setattr(bm25, "TIE_MARGIN", 2)
    corpus = {f"d{i}": "same text" for i in range(6)}
    args = {"k1": 1.5, "b": 0.75, "method": "lucene", "stopwords": "en"}
    with pytest.raises(ValueError, match="more than 2 documents tie at rank 1"):
        bm25.retrieve(corpus, {"q": "same"}, k=1, **args)


def test_status_headline_prefers_train_and_labels_test() -> None:
    both = {"test": {"RR@10": 0.5}, "train": {"RR@10": 0.25}}
    assert cli._headline(both) == "train: RR@10=0.2500"
    assert cli._headline({"test": {"RR@10": 0.5}}) == "test (report only): RR@10=0.5000"


def test_toc_check_heading_forms_and_fetch_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zipfile

    from docx import Document
    from docx.enum.style import WD_STYLE_TYPE
    from docx.oxml import parse_xml

    from info_retrieval import specdoc

    doc = Document()
    for name in ("toc 1", "toc 2"):
        doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    for text, style in (
        ("Foreword\t5", "toc 1"),
        ("5\tProcedures\t6", "toc 1"),
        ("5.1\tRegistration\t7", "toc 2"),
        ("5.2\tDeregistration\t8", "toc 2"),
        ("Annex A (informative):\tExamples\t9", "toc 1"),
    ):
        doc.add_paragraph(text, style=style)
    doc.add_heading("Foreword", level=1)
    doc.add_heading("5 Procedures", level=1)  # numbered, typed with a space
    doc.add_heading("5.1\tRegistration (moved)", level=2)
    namespace = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = doc.add_paragraph("Kept ")
    body._p.append(parse_xml(f"<w:moveTo {namespace}><w:r><w:t>moved</w:t></w:r></w:moveTo>"))
    doc.add_heading("5.1.1\tToo deep for the contents", level=3)
    doc.add_heading("Annex A (informative):\nExamples", level=8)
    doc.save(str(tmp_path / "24501-f70.docx"))
    with (tmp_path / "24501-f70.docx").open("rb") as handle:
        entries = specdoc.toc(handle, "24.501", "15.7.0")
    assert [(e["level"], e["number"], e["title"]) for e in entries] == [
        (1, "foreword", "Foreword"),
        (1, "5", "Procedures"),
        (2, "5.1", "Registration"),
        (2, "5.2", "Deregistration"),
        (1, "A", "Annex A (informative): Examples"),
    ]
    assert specdoc.audit(tmp_path / "24501-f70.docx")["space_numbered_headings"] == 1
    folder = tmp_path / "remote" / "24_series" / "24.501"
    folder.mkdir(parents=True)
    with zipfile.ZipFile(folder / "24501-f70.zip", "w") as archive:
        archive.write(tmp_path / "24501-f70.docx", "24501-f70.docx")
    with zipfile.ZipFile(folder / "24501-f80.zip", "w") as archive:
        archive.writestr("24501-f80.doc", "binary")
    nas = {
        "kind": "tgpp",
        "base_url": (tmp_path / "remote").as_uri(),
        "specs": {"24.501": ["15.7.0"]},
    }
    monkeypatch.chdir(tmp_path)
    (tmp_path / "params.yaml").write_text(json.dumps({"sources": {"nas": nas}, "runs": {}}))
    _fetch_locked("nas")
    clauses = {c["clause"]: c for c in layout.read_jsonl(tmp_path / "data/nas/corpus.jsonl")}
    assert clauses["5"]["title"] == "Procedures" and "Kept moved" in clauses["5.1"]["text"]
    cli.main(["check-toc", "nas"])
    report = json.loads((tmp_path / "results/sources/nas_toc_check.json").read_text())
    doc_ = report["documents"]["24.501@15.7.0"]
    assert (doc_["toc_entries"], doc_["toc_depth"], doc_["clauses_deeper_than_toc"]) == (5, 2, 1)
    assert doc_["exceptions"]["toc entry without clause"]["first"] == [
        "24.501@15.7.0#5.2: Deregistration"
    ]
    assert doc_["exceptions"]["title differs"]["total"] == 1 and not doc_["passes"]
    lock = json.loads((tmp_path / "sources.lock.json").read_text())
    lock["nas"]["24501-f70.zip"] = "0" * 64
    (tmp_path / "sources.lock.json").write_text(json.dumps(lock))
    with pytest.raises(SystemExit, match="expected 0000"):
        cli.main(["fetch", "nas"])
    nas["specs"] = {"24.501": ["15.8.0"]}
    (tmp_path / "params.yaml").write_text(json.dumps({"sources": {"nas": nas}, "runs": {}}))
    with pytest.raises(SystemExit, match="0 files to parse"):
        cli.main(["fetch", "nas"])
