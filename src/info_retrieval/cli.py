"""Command-line entry point. Each pipeline stage in dvc.yaml calls one subcommand.

Commands print a few lines at most; full records go to files under results/.
"""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from info_retrieval import (
    bm25,
    census,
    collection,
    hashing,
    pairtest,
    provenance,
    runqueue,
    sources,
    specdoc,
    tables,
)
from info_retrieval.evaluate import evaluate

PARAMS = Path("params.yaml")
EXPERIMENTS = Path("experiments")
RESULTS = Path("results")


def load_run_params(run_id: str) -> dict[str, Any]:
    runs: dict[str, dict[str, Any]] = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["runs"]
    if run_id not in runs:
        raise SystemExit(f"unknown run '{run_id}'; defined in {PARAMS}: {', '.join(runs)}")
    return runs[run_id]


def load_spec(run_id: str) -> dict[str, Any]:
    """The experiment record; a grid cell ``<id>__<variant>`` uses the record of ``<id>``."""
    path = EXPERIMENTS / f"{run_id.split('__', 1)[0]}.yaml"
    spec: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    return spec


def _write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def cmd_fetch(name: str) -> None:
    spec = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["sources"][name]
    record = sources.fetch(name, spec, Path("data"))
    record["manifest sha256"] = hashing.sha256_json(hashing.build_manifest(Path("data") / name))
    _write_json(RESULTS / "sources" / f"{name}.json", record)
    print(f"{name}: {_source_line(record)}")


def _source_line(record: dict[str, Any]) -> str:
    if isinstance(record["documents"], list):
        return f"{len(record['documents'])} documents, {record['clauses']} clauses"
    commit = record["commit"][:12]
    return f"{record['documents']} documents, {record['queries']} queries, commit {commit}"


def _by_document(path: Path) -> dict[str, list[dict[str, Any]]]:
    documents: dict[str, list[dict[str, Any]]] = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            documents.setdefault(f"{row['spec']}@{row['version']}", []).append(row)
    return documents


def cmd_check_parse(name: str) -> None:
    """Compare the clauses of source ``name`` with our .docx parse of the same spec@version."""
    check = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["sources"][name]["check"]
    theirs = _by_document(Path("data") / name / "corpus.jsonl")
    ours = {
        key: docx
        for key, rows in _by_document(Path("data") / check["against"] / "corpus.jsonl").items()
        if (docx := [row for row in rows if row["parser"] == "docx"])
    }
    band = (check["ratio_band"][0], check["ratio_band"][1])
    report: dict[str, Any] = {"against": check["against"], "rule": check, "documents": {}}
    report["not_compared"] = {
        key: f"no docx parse in {check['against']}" if key in theirs else f"not in {name}"
        for key in sorted(set(theirs) ^ set(ours))
    }
    pairs = []
    for key in sorted(set(theirs) & set(ours)):
        result = specdoc.compare(ours[key], theirs[key], band)
        result["passes"] = (
            result["matched_share_of_theirs"] >= check["min_matched_share"]
            and result["matched_share_of_ours"] >= check["min_matched_share"]
            and result["length_ratio"]["within_share"] >= check["min_within_band_share"]
        )
        report["documents"][key] = result
        mine = {row["clause"]: row for row in ours[key]}
        pairs += [(mine[row["clause"]], row) for row in theirs[key] if row["clause"] in mine]
        print(
            f"{key}: matched {result['matched']} of {result['numbered']['ours']} ours /"
            f" {result['numbered']['theirs']} theirs, within band"
            f" {result['length_ratio']['within_share']:.4f}, passes {result['passes']}"
        )
    _write_json(RESULTS / "sources" / f"{name}_parse_check.json", report)
    rows = specdoc.sample(pairs, check["sample_size"], check["sample_chars"])
    with (RESULTS / "sources" / f"{name}_parse_sample.jsonl").open("w", encoding="utf-8") as out:
        out.writelines(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)


def _jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


def _capped(items: list[Any], cap: int = 50) -> dict[str, Any]:
    return {"total": len(items), "first": items[:cap]}


def _header_miss(record: dict[str, Any]) -> str:
    """Why a table has no header row, from its cells' paragraph styles (a fixed rule)."""

    def styles(rows: set[int]) -> set[str]:
        return {
            p.get("style", "")
            for c in record["cells"]
            if c["row"] in rows
            for p in c["paragraphs"]
            if p.get("text", "").strip()
        }

    first, later = styles({1}), styles(set(range(2, record["n_rows"] + 1)))
    if record["n_rows"] < 2:
        return "single row"
    if "TH" in first:
        return "caption row (TH) inside the table"
    if "TAH" in later:
        return "TAH only below the first row"
    if first and first <= {"TAC"}:
        return "first row in TAC (header styled as data)"
    if record["n_cols"] == 2:
        return "two columns, no header style (key-value)"
    if first and first <= {"TAL"}:
        return "first row in TAL (no header style)"
    return (
        "other: " + ",".join(sorted(x or "no style" for x in first)) if first else "first row empty"
    )


def _fidelity(folder: Path, records: list[dict[str, Any]]) -> dict[str, Any]:
    """experiments/p3_table_fidelity.yaml: every table of every .docx-parsed document read
    from the XML and compared with its stored record (inventory, round trip, HTML round trip),
    and the reasons tables have no header row."""
    summaries = json.loads((folder / "source.json").read_text(encoding="utf-8"))["documents"]
    report: dict[str, Any] = {"documents": {}}
    for summary in summaries:
        key = f"{summary['spec']}@{summary['version']}"
        mine = [
            r for r in records if f"{r['spec']}@{r['version']}" == key and r["parser"] == "docx"
        ]
        if not mine:
            continue
        file = mine[0]["source"]["file"]
        archive = folder / "raw" / summary["origin"].rsplit("/", 1)[1]
        raw = (
            zipfile.ZipFile(archive).read(file)
            if archive.suffix == ".zip"
            else (folder / "raw" / "mirror" / file).read_bytes()
        )
        by_index = {r["locator"]["table_index"]: r for r in mine}
        children = {r["_id"]: r for r in mine if r["parent"]}
        source_total: Counter[str] = Counter()
        stored_total: Counter[str] = Counter()
        failing: dict[str, list[str]] = {}
        exact = html = 0
        elements = specdoc.table_elements(io.BytesIO(raw))
        for i, tbl in enumerate(elements):
            record = by_index.get(i)
            if record is None:
                failing.setdefault("not stored", []).append(f"table_index {i}")
                continue
            seen, kept = tables.source_inventory(tbl), tables.stored_inventory(record)
            source_total.update(seen)
            stored_total.update(kept)
            problems = tables.round_trip(tbl, record)
            exact += not problems
            problems += [
                item
                for item in tables.INVENTORY
                if item not in tables.NOT_STORED and seen[item] != kept[item]
            ]
            nested = [c for c in children.values() if c["parent"] == record["_id"]]
            inner = sum(len(c["tc"].findall(f"{tables.W}tbl")) for c in tables._cells(tbl)[0])
            if inner != len(nested):
                problems.append("nesting")
            back = tables.from_html(tables.to_html(record, children))
            expected = [record] + [children[r["_id"]] for r in back[1:] if r["_id"] in children]
            same = back == expected
            html += same
            problems += [] if same else ["html"]
            for problem in problems:
                failing.setdefault(problem, []).append(record["_id"])
        report["documents"][key] = {
            "tables": len(elements),
            "round_trip_exact": round(exact / max(len(elements), 1), 4),
            "html_exact": round(html / max(len(elements), 1), 4),
            "passes": not failing,
            "mismatches": {k: _capped(v, 200) for k, v in sorted(failing.items())},
            "inventory": {
                item: {"source": source_total[item], "stored": stored_total[item]}
                for item in tables.INVENTORY
            },
            "not_stored": sorted(tables.NOT_STORED),
        }
        print(f"{key}: {len(elements)} tables, round trip {exact}, html {html}")
    missing: dict[str, list[str]] = {}
    docx = [r for r in records if r["parser"] == "docx"]
    for record in sorted(docx, key=lambda r: r["_id"]):
        if not record["header_rows"]:
            missing.setdefault(_header_miss(record), []).append(record["_id"])
    report["header_missing"] = {
        "tables": len(docx),
        "without_header": sum(len(v) for v in missing.values()),
        "categories": {k: {"total": len(v), "first": v[:2]} for k, v in sorted(missing.items())},
    }
    return report


def _table_type(record: dict[str, Any]) -> str:
    """Sample stratum of a table record (a fixed, mechanical rule on its structure and title)."""
    if not record["header_rows"] and record["parser"] == "docx" and not record["parent"]:
        return "no header: " + _header_miss(record)
    title = record["title"].lower()
    heads = " ".join(c["text"] for c in record["cells"] if c["header"])
    if record["parent"]:
        return "nested"
    if record["layout"] == "bits":
        return "bit_layout"
    if "timer" in title:
        return "timer"
    if "cause" in title:
        return "cause_values"
    if "IEI" in heads and record["n_rows"] >= 10:
        return "message_content"
    if any(c["header"] and c["colspan"] > 1 for c in record["cells"]):
        return "merged_header"
    return "uncaptioned" if record["kind"] == "uncaptioned" else "other"


def cmd_check_tables(name: str) -> None:
    """Caption binding, label uniqueness, reference resolution and table shape per document,
    with table counts against the mirror by clause, and a stratified sample by eye."""
    config = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["sources"][name]["table_check"]
    data = Path("data")
    records = _jsonl(data / name / "tables.jsonl")
    clauses = _jsonl(data / name / "corpus.jsonl")
    mirror = _jsonl(data / config["mirror"] / "tables.jsonl") if config.get("mirror") else []
    summaries = json.loads((data / name / "source.json").read_text(encoding="utf-8"))["documents"]
    report: dict[str, Any] = {"rule": config["rule"], "documents": {}}
    for summary in summaries:
        key = f"{summary['spec']}@{summary['version']}"
        mine = [r for r in records if f"{r['spec']}@{r['version']}" == key]
        top = [r for r in mine if r["parent"] is None]
        labels = Counter(r["label"] for r in mine if r["kind"] == "table")
        known = set(labels)
        refs = [
            (m.group(1), c["_id"], " ".join(c["text"][m.start() : m.end() + 50].split()))
            for c in clauses
            if f"{c['spec']}@{c['version']}" == key
            for m in tables.reference_matches(c["text"])
        ]
        in_clause: dict[str, list[str]] = {}
        for r in top:
            in_clause.setdefault(r["clause"], []).append(f"{r['kind']}:{r['label']}")
        dangling = sorted(
            {
                f"{label} in {clause}: {context} | tables in clause: {in_clause.get(clause, [])}"
                for label, clause, context in refs
                if label not in known
            }
        )
        resolved = sum(1 for label, _, _ in refs if label in known)
        share = round(resolved / len(refs), 4) if refs else 1.0
        # Correction C3: a reference also resolves leniently when its clause owns exactly one
        # Table (the specification mislabels that caption); a caption bound to nothing is a
        # binding failure only if its clause holds an uncaptioned table.
        owned = Counter(r["clause"] for r in top if r["kind"] == "table")
        lenient = sum(1 for label, c, _ in refs if label in known or owned[c] == 1)
        lenient_share = round(lenient / len(refs), 4) if refs else 1.0
        loose = {r["clause"] for r in top if r["kind"] == "uncaptioned"}
        failures = [u for u in summary.get("unbound_table_captions", []) if u["clause"] in loose]
        unbound = summary.get("unbound_table_captions", [])
        duplicates = sorted(label for label, n in labels.items() if n > 1)
        result: dict[str, Any] = {
            "tables_by_kind": dict(sorted(Counter(r["kind"] for r in mine).items())),
            "top_level": len(top),
            "bound_captions": sum(1 for r in top if r["kind"] in {"table", "figure"}),
            "unbound_table_captions": _capped(unbound),
            "uncaptioned": _capped(
                [
                    {"_id": r["_id"], "clause": r["clause"]}
                    for r in top
                    if r["kind"] == "uncaptioned"
                ]
            ),
            "duplicate_table_labels": _capped(duplicates),
            "references": {
                "total": len(refs),
                "resolved": resolved,
                "share": share,
                "lenient_share": lenient_share,
            },
            "binding_failures": _capped(failures),
            "dangling_references": _capped(dangling),
            "spans": {
                "colspan_cells": sum(1 for r in mine for c in r["cells"] if c["colspan"] > 1),
                "rowspan_cells": sum(1 for r in mine for c in r["cells"] if c["rowspan"] > 1),
                "nested_tables": sum(1 for r in mine if r["parent"]),
                "bit_layouts": sum(1 for r in mine if r["layout"] == "bits"),
                "header_rows_found": sum(1 for r in mine if r["header_rows"]),
            },
            "passes": {
                "captions_bound": not unbound,
                "labels_unique": not duplicates,
                "references_resolve": share >= config["rule"]["min_reference_share"],
            },
        }
        theirs = [r for r in mirror if f"{r['spec']}@{r['version']}" == key]
        if theirs:
            ours_by = Counter(r["clause"] for r in top)
            theirs_by = Counter(r["clause"] for r in theirs)
            differ = [
                {"clause": c, "ours": ours_by[c], "mirror": theirs_by[c]}
                for c in sorted(set(ours_by) | set(theirs_by), key=specdoc._clause_key)
                if ours_by[c] != theirs_by[c]
            ]
            result["mirror"] = {
                "ours_top_level": len(top),
                "mirror_tables": len(theirs),
                "mirror_continuations": sum(1 for r in theirs if r["continuation"]),
                "mirror_by_kind": dict(sorted(Counter(r["kind"] for r in theirs).items())),
                "clauses_that_differ": _capped(differ),
            }
        report["documents"][key] = result
        print(f"{key}: {len(top)} tables, passes {result['passes']}")
    _write_json(RESULTS / "sources" / f"{name}_table_check.json", report)
    _write_json(
        RESULTS / "sources" / f"{name}_table_fidelity.json", _fidelity(data / name, records)
    )
    picks: dict[str, list[dict[str, Any]]] = {}
    for record in sorted(records, key=lambda r: hashlib.sha256(r["_id"].encode()).hexdigest()):
        group = picks.setdefault(_table_type(record), [])
        if (
            len(group) < config["sample"]["per_type"]
            or record["_id"] in config["sample"]["include"]
        ):
            group.append(record)
    sample = config["sample"]
    children = {r["_id"]: r for r in records if r["parent"]}
    rows = []
    for kind, group in sorted(picks.items()):
        for record in group:
            row = {
                "_id": record["_id"],
                "type": kind,
                "caption": f"{record['kind']} {record['label'] or ''}: {record['title']}".strip(),
                "size": f"{record['n_rows']} x {record['n_cols']}",
                "cells": [c for c in record["cells"] if c["row"] <= sample["rows"]],
                "rendered": tables.render(record)[: sample["chars"]],
                "html": re.sub(r" data-record='[^']*'", "", tables.to_html(record, children))[
                    : sample.get("html_chars", 1500)
                ],
            }
            rows.append(row)
    with (RESULTS / "sources" / f"{name}_table_sample.jsonl").open("w", encoding="utf-8") as out:
        out.writelines(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)


def cmd_manifest(run_id: str) -> None:
    data = Path(load_run_params(run_id)["data"])
    manifest = hashing.build_manifest(data)
    _write_json(RESULTS / run_id / "manifest.json", manifest)
    print(f"{run_id}: manifest of {len(manifest)} files, {hashing.sha256_json(manifest)[:12]}")


def cmd_retrieve(run_id: str) -> None:
    params = load_run_params(run_id)
    data = Path(params["data"])
    stored = json.loads((RESULTS / run_id / "manifest.json").read_text(encoding="utf-8"))
    if problems := hashing.verify_manifest(data, stored):
        raise SystemExit(f"{run_id}: {data} differs from its manifest: {problems[:5]}")
    corpus = collection.read_jsonl_texts(data / "corpus.jsonl", params["fields"])
    queries = collection.read_jsonl_texts(data / "queries.jsonl", ["text"])
    run = bm25.retrieve(corpus, queries, k=params["k"], **params["bm25"])
    out = RESULTS / run_id
    collection.write_run(run, out / "run.trec", tag=run_id)
    record = provenance.collect(
        experiment=run_id,
        goal=str(load_spec(run_id).get("hypothesis", "")),
        method={
            "retrieval": {
                "name": "bm25s",
                "k": params["k"],
                "fields": params["fields"],
                **params["bm25"],
            }
        },
        data={
            "collection": data.as_posix(),
            "source": json.loads((data / "source.json").read_text(encoding="utf-8"))
            if (data / "source.json").exists()
            else "committed fixture",
            "manifest sha256": hashing.sha256_json(hashing.build_manifest(data)),
            "params sha256": hashing.sha256_json(params),
        },
    )
    (out / "metadata.yaml").write_text(yaml.safe_dump(record, sort_keys=False), encoding="utf-8")
    print(f"{run_id}: {len(queries)} queries over {len(corpus)} documents -> {out / 'run.trec'}")


def cmd_evaluate(run_id: str) -> None:
    """Score the run on every split: ``qrels.tsv`` is ``test``, ``qrels_<name>.tsv`` is <name>."""
    params = load_run_params(run_id)
    out = RESULTS / run_id
    run = collection.read_run(out / "run.trec")
    metrics: dict[str, dict[str, float]] = {}
    with (out / "per_query.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for path in sorted(Path(params["data"]).glob("qrels*.tsv")):
            split = path.stem.removeprefix("qrels").removeprefix("_") or "test"
            metrics[split], per_query = evaluate(
                collection.read_qrels(path), run, params["measures"]
            )
            for row in per_query:
                handle.write(json.dumps({"split": split, **row}, sort_keys=True) + "\n")
            scores = "  ".join(f"{m}={v:.4f}" for m, v in metrics[split].items())
            print(f"{run_id} {split}: {scores}")
    _write_json(out / "metrics.json", metrics)


def _stale_stages() -> set[str] | None:
    """Run ids with out-of-date stages according to DVC, or None if DVC cannot say."""
    try:
        out = subprocess.run(
            ["dvc", "status", "--json"], capture_output=True, text=True, check=True
        ).stdout
        return {name.split("@", 1)[1] for name in json.loads(out or "{}") if "@" in name}
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError):
        return None


def _headline(metrics: dict[str, dict[str, float]]) -> str:
    """Scores to look at: the train split where a run has one; test numbers are for reporting
    only and are labelled so, never used to choose between runs."""
    split = "train" if "train" in metrics else "test"
    label = "train" if split == "train" else "test (report only)"
    return f"{label}: " + "  ".join(f"{m}={v:.4f}" for m, v in metrics[split].items())


def status_rows() -> list[tuple[str, str, str, str]]:
    runnable: dict[str, Any] = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["runs"]
    ids = sorted({p.stem for p in EXPERIMENTS.glob("*.yaml")} | set(runnable))
    stale = _stale_stages()
    rows = []
    for run_id in ids:
        spec = load_spec(run_id)
        metrics_path = RESULTS / run_id / "metrics.json"
        if run_id == PAIRS_ID and (RESULTS / run_id / "pairs.json").exists():
            rows.extend(_pair_rows(str(spec.get("status", "unregistered")), stale))
            continue
        if run_id not in runnable and metrics_path.exists():
            found = json.loads(metrics_path.read_text(encoding="utf-8"))
            h = found["masked"]["clause"]["H"]
            state = "census"
            headline = f"H masked ({found['verdict']}): " + "  ".join(
                f"{k}={h[k]:.4f}" for k in ("overall", "RELEASE", "SPEC", "SCOPE")
            )
        elif run_id not in runnable:
            state, headline = "no pipeline", str(spec.get("decision_rule", ""))
        elif not metrics_path.exists():
            state, headline = "not run", str(spec.get("decision_rule", ""))
        else:
            state = "unknown" if stale is None else ("stale" if run_id in stale else "up to date")
            headline = _headline(json.loads(metrics_path.read_text(encoding="utf-8")))
        rows.append((run_id, str(spec.get("status", "unregistered")), state, headline))
    return rows


def _pair_rows(status: str, stale: set[str] | None) -> list[tuple[str, str, str, str]]:
    """One row per E2 configuration, then the registered expectations as far as they can be read."""
    found = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in _pair_metrics()}
    rows = []
    for name, metrics in sorted(found.items()):
        state = "unknown" if stale is None else ("stale" if name in stale else "up to date")
        rows.append((f"{PAIRS_ID}/{name}", status, state, pairtest.headline(metrics)))
    readings = pairtest.hypotheses(found)
    for h, by in readings.items():
        text = "  ".join(f"{r}: {v['reading']} {v['ci']}" for r, v in sorted(by.items()))
        rows.append((f"{PAIRS_ID} {h}", status, "derived", text or "needs runs not committed yet"))
    return rows


def _pair_metrics() -> list[Path]:
    return sorted((RESULTS / PAIRS_ID).glob("*/metrics.json"))


def cmd_status() -> None:
    for path in sorted((RESULTS / "sources").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if path.stem.endswith("_table_eval"):
            continue  # the p2 record; no stage writes it any more
        if path.stem.endswith("_toc_check"):
            passed = sum(doc["passes"] for doc in record["documents"].values())
            print(f"toc check {path.stem}: {passed} of {len(record['documents'])} documents pass")
            continue
        if path.stem.endswith("_table_fidelity"):
            passed = sum(doc["passes"] for doc in record["documents"].values())
            print(
                f"table fidelity {path.stem}: {passed} of {len(record['documents'])} documents pass"
            )
            continue
        elif path.stem.endswith("_table_check"):
            passed = sum(all(doc["passes"].values()) for doc in record["documents"].values())
            print(f"table check {path.stem}: {passed} of {len(record['documents'])} documents pass")
        elif path.stem.endswith("_parse_check"):
            passed = sum(doc["passes"] for doc in record["documents"].values())
            print(f"parse check {path.stem}: {passed} of {len(record['documents'])} documents pass")
        else:
            print(f"source {path.stem}: {_source_line(record)}")
    rows = [("experiment", "status", "pipeline", "result or decision rule"), *status_rows()]
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    for row in rows:
        print(
            "  ".join(cell.ljust(w) for cell, w in zip(row, widths, strict=False)) + "  " + row[3]
        )


def _toc_key(number: str) -> int:
    return len(number.split("."))


def cmd_check_toc(name: str) -> None:
    """experiments/p4_hardening.yaml: our clauses against each document's own table of
    contents, both ways, down to the depth the contents reach."""
    data = Path("data") / name
    clauses = _jsonl(data / "corpus.jsonl")
    entries = _jsonl(data / "toc.jsonl")
    report: dict[str, Any] = {"documents": {}}
    for key in sorted({f"{e['spec']}@{e['version']}" for e in entries}):
        contents: dict[str, str] = {}
        for e in (e for e in entries if f"{e['spec']}@{e['version']}" == key):
            n, k = e["number"], 2
            while n in contents:  # a repeated number gets ~2, like clause numbers
                n, k = f"{e['number']}~{k}", k + 1
            contents[n] = e["title"]
        mine = [c for c in clauses if f"{c['spec']}@{c['version']}" == key]
        ours = {c["clause"]: c["title"] for c in mine}
        style = {c["clause"]: c["locator"].get("style", "") for c in mine}
        numbered = [n for n in contents if specdoc.NUMBERED.match(n.split("~")[0])]
        depth = max((_toc_key(n.split("~")[0]) for n in numbered), default=0)
        scope = {n for n in ours if _toc_key(n.split("~")[0]) <= depth}
        deeper = len(ours) - len(scope)
        missing = sorted(set(contents) - set(ours), key=specdoc._clause_key)
        titles = sorted(
            (
                n
                for n in set(contents) & set(ours)
                if specdoc._norm(contents[n]) != specdoc._norm(ours[n])
            ),
            key=specdoc._clause_key,
        )
        absent = sorted(scope - set(contents), key=specdoc._clause_key)
        exceptions = {
            "toc entry without clause": [f"{key}#{n}: {contents[n]}" for n in missing],
            "title differs": [
                f"{key}#{n}: toc {contents[n]!r} / clause {ours[n]!r}" for n in titles
            ],
            "clause not in toc": [f"{key}#{n}: {ours[n]}" for n in absent if style[n] != "H6"],
            # 3GPP's H6 style has no outline level, so a contents field built from outline
            # levels leaves such headings out by construction.
            "clause not in toc, style H6": [
                f"{key}#{n}: {ours[n]}" for n in absent if style[n] == "H6"
            ],
        }
        matched = len(set(contents) & set(ours)) - len(titles)
        report["documents"][key] = {
            "toc_entries": len(contents),
            "toc_depth": depth,
            "toc_levels": sorted(
                {e["level"] for e in entries if f"{e['spec']}@{e['version']}" == key}
            ),
            "clauses": len(ours),
            "clauses_in_scope": len(scope),
            "clauses_deeper_than_toc": deeper,
            "toc_matched": matched,
            "clauses_matched": len(scope & set(contents)) - sum(1 for n in titles if n in scope),
            "exceptions": {k: _capped(v, 100) for k, v in exceptions.items()},
            "passes": not any(exceptions.values()),
        }
        print(
            f"{key}: {len(contents)} toc entries, depth {depth}, exceptions "
            f"{ {k: len(v) for k, v in exceptions.items()} }"
        )
    _write_json(RESULTS / "sources" / f"{name}_toc_check.json", report)


def cmd_census(run_id: str) -> None:
    """experiments/e1_collision_census.yaml: near-identical clauses and tables at different
    addresses, harmful or confusable, by axis, under both normalisations."""
    config = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["census"]
    data = Path("data") / config["source"]
    found, excluded = census.units(
        _jsonl(data / "corpus.jsonl"),
        _jsonl(data / "tables.jsonl"),
        min(config["sensitivity"]["min_tokens"]),
    )
    floor, near, low = config["min_tokens"], config["near"], config["similar"]
    pairs = census.candidates(found, config["perms"], config["bands"], config["seed"])
    rows = {m: census.scored(found, pairs, m == "masked", low) for m in ("masked", "unmasked")}
    short = Counter(
        u["kind"] for u in found if len(u["tokens"]) < floor
    )  # between the sensitivity floor and the registered floor
    metrics: dict[str, Any] = {
        "census": True,
        "rule": {"min_tokens": floor, "near": near, "similar": low},
        "excluded": {
            kind: dict(sorted((excluded[kind] + Counter({"short": short[kind]})).items()))
            for kind in ("clause", "table")
        },
        "candidate_pairs": len(pairs),
        "candidate_recall": census.recall(found, pairs, config["recall_sample"], low),
    }
    for mode, scored_rows in rows.items():
        metrics[mode] = {
            kind: {
                **census.shares(found, scored_rows, kind, floor, near),
                "diff_mix": census.mix(scored_rows, found, kind, near),
                "group_sizes": census.groups(found, scored_rows, kind, near),
            }
            for kind in ("clause", "table")
        }
    masked = rows["masked"]
    metrics["sensitivity"] = {
        "min_tokens": {
            str(n): census.shares(found, masked, "clause", n, near)["H"]["overall"]
            for n in config["sensitivity"]["min_tokens"]
        },
        "threshold": {
            str(t): census.shares(found, masked, "clause", floor, t)["H"]["overall"]
            for t in config["sensitivity"]["threshold"]
        },
    }
    metrics["robustness"] = {
        mode: {
            kind: census.robustness(
                found, scored_rows, kind, floor, near, config["release_corpora"]
            )
            for kind in ("clause", "table")
        }
        for mode, scored_rows in rows.items()
    }
    narrow = metrics["robustness"]["masked"]["clause"]["H"]["substitution_no_templates"]
    best = max(narrow["overall"], narrow["RELEASE_aligned"])
    metrics["robustness_reading"] = (
        "robustly supported"
        if best >= 0.15
        else "supported in a narrower form"
        if best >= 0.05
        else "the registered H was mostly classifier breadth"
    )
    h = metrics["masked"]["clause"]["H"]["overall"]
    metrics["verdict"] = "dropped" if h < 0.05 else "weak" if h < 0.15 else "supports"
    out = RESULTS / run_id
    _write_json(out / "metrics.json", metrics)

    def in_scope(row: dict[str, Any]) -> bool:
        return all(len(found[row[k]]["tokens"]) >= floor for k in ("i", "j"))

    harmful = [r for r in masked if r["sim"] >= near and census.harmful(r) and in_scope(r)]
    minimal = sorted(
        (
            {
                "a": found[r["i"]]["id"],
                "b": found[r["j"]]["id"],
                "kind": found[r["i"]]["kind"],
                "axis": r["axis"],
                "sim": r["sim"],
                "classes": dict(sorted(r["classes"].items())),
                "minimal": r["substitution"],
            }
            for r in harmful
        ),
        key=lambda p: (p["a"], p["b"]),
    )
    with (out / "minimal_pairs.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(p, sort_keys=True) + "\n" for p in minimal)
    sample = []
    confusable = [r for r in masked if r["exact"] and in_scope(r)]
    for chosen, size in (
        (harmful, config["sample"]["harmful"]),
        (confusable, config["sample"]["confusable"]),
    ):
        clauses = [r for r in chosen if found[r["i"]]["kind"] == "clause"]
        order = sorted(
            clauses,
            key=lambda r: hashlib.sha256(
                f"{found[r['i']]['id']}|{found[r['j']]['id']}".encode()
            ).hexdigest(),
        )
        by_axis: dict[str, list[dict[str, Any]]] = {}
        for r in order:
            by_axis.setdefault(r["axis"], []).append(r)
        picked: list[dict[str, Any]] = []
        while len(picked) < size and any(by_axis.values()):
            for name in sorted(by_axis):
                if by_axis[name] and len(picked) < size:
                    picked.append(by_axis[name].pop(0))
        for r in picked:
            a, b = found[r["i"]], found[r["j"]]
            first = r["first"] or (0, 0)
            sample.append(
                {
                    "a": a["id"],
                    "b": b["id"],
                    "axis": r["axis"],
                    "sim": r["sim"],
                    "type": "confusable" if r["exact"] else "harmful",
                    "diff_tokens": census.diff_tokens(a, b, True),
                    "classes": r["classes"],
                    "context_a": census.context(a, first[0]),
                    "context_b": census.context(b, first[1]),
                }
            )
    with (out / "pairs_sample.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(p, ensure_ascii=False, sort_keys=True) + "\n" for p in sample)
    _review_sheet(
        found, [r for r in harmful if found[r["i"]]["kind"] == "clause"], config["review"], out
    )
    clause = metrics["masked"]["clause"]["H"]
    print(
        f"{run_id}: H masked overall {clause['overall']} ({metrics['verdict']}),"
        f" {len(minimal)} harmful pairs"
    )


def _review_sheet(found: list[Any], harmful: list[dict[str, Any]], size: int, out: Path) -> None:
    """review_sample.csv: ``size`` harmful clause pairs for people to label, stratified by axis
    and by tier, lowest sha256 of the pair id first; the label columns stay empty."""

    def tier(r: dict[str, Any]) -> str:
        return (
            "substitution"
            if r["substitution"]
            else "strict only"
            if r["strict"]
            else "registered only"
        )

    def pair_id(r: dict[str, Any]) -> str:
        return f"{found[r['i']]['id']}|{found[r['j']]['id']}"

    strata: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in sorted(harmful, key=lambda r: hashlib.sha256(pair_id(r).encode()).hexdigest()):
        strata.setdefault((r["axis"], tier(r)), []).append(r)
    picked: list[dict[str, Any]] = []
    while len(picked) < size and any(strata.values()):
        for key in sorted(strata):
            if strata[key] and len(picked) < size:
                picked.append(strata[key].pop(0))
    with (out / "review_sample.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "a",
                "b",
                "axis",
                "tier",
                "sim",
                "diff_tokens",
                "context_a",
                "context_b",
                "substantive (y/n)",
                "note",
            ]
        )
        for r in sorted(picked, key=lambda r: (r["axis"], tier(r), pair_id(r))):
            a, b = found[r["i"]], found[r["j"]]
            first = r["first"] or (0, 0)
            writer.writerow(
                [
                    a["id"],
                    b["id"],
                    r["axis"],
                    tier(r),
                    r["sim"],
                    json.dumps(census.diff_tokens(a, b, True), ensure_ascii=False),
                    census.context(a, first[0], 100),
                    census.context(b, first[1], 100),
                    "",
                    "",
                ]
            )


def cmd_lock_hashes(name: str) -> None:
    """Record the sha256 of the files already downloaded for a source in sources.lock.json."""
    found = sources.lock_hashes(name, Path("data"))
    print(f"{name}: {len(found)} files recorded in {sources.LOCK}")


def cmd_queue(name: str | None, dry_run: bool | None, hosted: bool, branch: str | None) -> None:
    """Run ``gpu/queue/<name>.yaml``; ``dry_run`` None takes the file's ``dry_run``. With
    ``branch`` (gpu-run/<queue>/<id>) the queue is the branch's, and a live run that did
    something opens a pull request from the branch."""
    if branch:
        name = runqueue.branch_queue(branch)
    if not name:
        raise SystemExit("ir queue: give a queue name or --branch gpu-run/<queue>/<id>")
    settings, configs = runqueue.load(runqueue.QUEUES / f"{name}.yaml")
    dry = bool(settings["dry_run"]) if dry_run is None else dry_run
    meta: dict[str, Any] = {
        "queue": name,
        "dry_run": dry,
        "runner": "hosted" if hosted else "gpu",
        "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
    }

    def write(records: list[dict[str, Any]]) -> None:
        _write_json(runqueue.LAST_RUN, {**meta, "configurations": records})

    fx = runqueue.Effects(name, hosted, settings["gpu_idle"], write)
    hooks = runqueue.Hooks(
        flag=fx.flag,
        now=fx.now,
        gpu=fx.gpu,
        prepare=fx.prepare,
        execute=fx.execute,
        commit=fx.commit,
        reset=fx.reset,
    )
    meta["started"] = fx.now().isoformat(timespec="seconds")
    meta["clock_offset_s"] = round(fx.offset.total_seconds()) if fx.offset is not None else 0
    checks: list[dict[str, Any]] = []
    if settings.get("diagnose") and not dry:
        from info_retrieval import dense

        model = settings["diagnose"]
        checks = dense.diagnose(
            _pairs_config()["retrievers"][model], settings.get("candidates") or []
        )
        meta["diagnostics"] = {"model": model, "checks": checks}
        write([])
    records = runqueue.run(configs, settings, hooks, dry)
    meta["finished"] = fx.now().isoformat(timespec="seconds")
    write(records)
    if not dry:
        subprocess.run(["git", "add", str(runqueue.LAST_RUN)], check=False)
        message = f"gpu queue {name}: summary of run {meta['run_id']} [skip ci]"
        if subprocess.run(["git", "diff", "--cached", "--quiet"], check=False).returncode:
            subprocess.run(["git", "commit", "-q", "-m", message], check=False)
            fx.push()
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as out:
            out.write(runqueue.summary_markdown(meta, records))
            if checks:
                out.write(runqueue.diagnostics_markdown(checks))
    for record in records:
        print(f"{record['id']}: {record['status']}")
    did = any(r["status"] == "ran" for r in records) or bool(checks)
    if branch and not dry and did and os.environ.get("GITHUB_TOKEN"):
        print(runqueue.pull_request(dict(os.environ), branch, name, headline_of(records, dry)))
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    headline, warning, fail = runqueue.outcome(records, dry, manual)
    print(headline)
    if warning:
        print(f"::warning title=GPU queue {name}::{warning}")
    if fail:
        print(f"::error title=GPU queue {name}::the GPU was busy, so nothing ran")
    # Red when the system checks or the project's own environment fail; the other candidates
    # are there to compare and are reported only.
    own = {"system", *[c["name"] for c in settings.get("candidates") or [] if not c.get("install")]}
    broken = [
        f"{c['candidate']}: {c['check']}"
        for c in checks
        if c["status"] != "ok" and c["candidate"] in own | {"lock"}
    ]
    if broken:
        print(f"::error title=GPU diagnostics::failed or crashed: {', '.join(broken)}")
    if fail or broken or any(r["status"] == "failed" for r in records):
        raise SystemExit(1)


def headline_of(records: list[dict[str, Any]], dry: bool) -> str:
    return runqueue.outcome(records, dry, manual=False)[0]


def cmd_gpu_resume() -> None:
    """Start the GPU queue again on every pending gpu-run branch (run by the GPU switch)."""
    for record in runqueue.resume(dict(os.environ)):
        print(f"{record['branch']}: {record.get('queue', '?')}: {record['action']}")


PAIRS_ID = "e2_pair_test"


def _pairs_config() -> dict[str, Any]:
    config: dict[str, Any] = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["pairs"]
    return config


def _pair_units(config: dict[str, Any]) -> list[pairtest.Unit]:
    data = Path("data") / config["source"]
    return pairtest.corpus(_jsonl(data / "corpus.jsonl"), config["min_tokens"])


def cmd_pairs_build(run_id: str) -> None:
    """experiments/e2_pair_test.yaml: E1's pairs -> queries (DVC cache) and their counts."""
    config = _pairs_config()
    units = _pair_units(config)
    rows = _jsonl(Path(config["pairs"]))
    queries, summary = pairtest.build(units, rows, config)
    out = RESULTS / run_id
    _write_json(out / "pairs.json", summary)
    with (out / "queries.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(q, sort_keys=True) + "\n" for q in queries)
    kept = {t: v["pairs_with_queries"] for t, v in summary["tiers"].items()}
    print(f"{run_id}: {len(units)} units, pairs with queries {kept}, {len(queries)} queries")


def cmd_pairs_embed(model: str) -> None:
    """Embeddings of both unit variants and of every query, for one dense model (GPU)."""
    from info_retrieval import dense

    config = _pairs_config()
    spec = config["retrievers"][model]
    units = _pair_units(config)
    queries = _jsonl(RESULTS / PAIRS_ID / "queries.jsonl")
    loaded, record = dense.load(spec)
    out = RESULTS / PAIRS_ID / "embeddings" / model
    out.mkdir(parents=True, exist_ok=True)
    record["encoded"] = {}
    inputs = {
        "plain": (pairtest.texts(units, "plain"), spec["document_prompt"]),
        "addressed": (pairtest.texts(units, "addressed"), spec["document_prompt"]),
        "queries": ([q["text"] for q in queries], spec["query_prompt"]),
    }
    for name, (texts, prompt) in inputs.items():
        found, truncated, seconds = dense.encode(loaded, texts, prompt, spec["batch"])
        np.save(out / f"{name}.npy", found)
        record["encoded"][name] = {"n": len(texts), "truncated": truncated, "seconds": seconds}
    _write_json(out.with_suffix(".json"), record)
    print(f"{model}: {record['encoded']}")


def cmd_pairs_run(name: str) -> None:
    """Rank every query of the pair test with one configuration and measure it."""
    config = _pairs_config()
    run = (config["runs"] | config["gpu_runs"] | config["hybrid_runs"])[name]
    spec = config["retrievers"][run["retriever"]]
    units = _pair_units(config)
    summary = json.loads((RESULTS / PAIRS_ID / "pairs.json").read_text(encoding="utf-8"))
    ids = "\n".join(u["id"] for u in units)
    if hashlib.sha256(ids.encode()).hexdigest() != summary["units_sha256"]:
        raise SystemExit(f"{name}: the units differ from those the queries were built on")
    queries = _jsonl(RESULTS / PAIRS_ID / "queries.jsonl")
    a = np.array([q["a"] for q in queries])
    b = np.array([q["b"] for q in queries])
    top = config["top"]
    if spec["kind"] == "bm25":
        scores = pairtest.bm25_scores(
            pairtest.texts(units, run["units"]), [q["text"] for q in queries], spec
        )
    elif spec["kind"] == "dense":
        folder = RESULTS / PAIRS_ID / "embeddings" / run["retriever"]
        scores = pairtest.matrix_scores(
            np.load(folder / "queries.npy"), np.load(folder / f"{run['units']}.npy")
        )
    else:
        parts = [
            dict(np.load(RESULTS / PAIRS_ID / f"{r}__{run['units']}" / "rankings.npz"))
            for r in spec["of"]
        ]
        scores = pairtest.fuse(parts, len(units), config["rrf_k"], top)
    ranked = pairtest.rank(scores, len(queries), a, b, top)
    out = RESULTS / PAIRS_ID / name
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out / "rankings.npz",
        top=ranked["top"],
        a_rank=ranked["a_rank"],
        b_rank=ranked["b_rank"],
        a_score=ranked["a_score"],
        b_score=ranked["b_score"],
    )
    rows = pairtest.outcomes(queries, ranked, top)
    metrics = {
        "experiment": PAIRS_ID,
        "configuration": name,
        "config": {**spec, "units": run["units"]},
        "units": len(units),
        "queries": len(queries),
        "results": pairtest.measure(queries, rows, config),
    }
    _write_json(out / "metrics.json", metrics)
    sample = pairtest.failures(queries, rows, units, config["failures"], config["primary_window"])
    with (out / "failures_sample.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(f, sort_keys=True) + "\n" for f in sample)
    print(f"{name}: {pairtest.headline(metrics, config['primary_window'])}")


def cmd_pairs_check(model: str) -> None:
    """Exercise the dense path on CPU: 300 units, a small model, the real measures. Prints the
    current commit of every dense model in params.yaml. Writes nothing under results/."""
    from info_retrieval import dense

    config = _pairs_config()
    for key, spec in config["retrievers"].items():
        if spec["kind"] == "dense":
            print(f"{key}: {spec['model']} head {dense.resolve(spec['model'])}")
            loaded, record = dense.load(spec, device="cpu")
            texts = ["The UE shall start timer T3510.", "The UE shall not start timer T3510."]
            asked, _, _ = dense.encode(loaded, texts[:1], spec["query_prompt"], 2)
            docs, _, _ = dense.encode(loaded, texts, spec["document_prompt"], 2)
            print(
                f"{key}: loads at {record['revision'][:7]} with {record['versions']},"
                f" {record['dimension']} dims, query-document scores {(asked @ docs.T).round(4)}"
            )
            del loaded
    spec = dict(config["retrievers"][model])
    spec["revision"] = spec["revision"] or dense.resolve(spec["model"])
    units = _pair_units(config)
    queries, _ = pairtest.build(units, _jsonl(Path(config["pairs"])), config)
    chosen = [q for q in queries if q["type"] == "content" and q["W"] == config["primary_window"]]
    chosen = chosen[:100]
    members = sorted({q["a"] for q in chosen} | {q["b"] for q in chosen})
    filler = [i for i in range(0, len(units), max(len(units) // 300, 1)) if i not in members]
    keep = sorted(members + filler[: max(300 - len(members), 0)])
    where = {old: new for new, old in enumerate(keep)}
    sample = [units[i] for i in keep]
    small = [{**q, "qid": n, "a": where[q["a"]], "b": where[q["b"]]} for n, q in enumerate(chosen)]
    loaded, record = dense.load(spec, device="cpu")
    docs, cut, seconds = dense.encode(loaded, pairtest.texts(sample, "plain"), "", spec["batch"])
    asked, _, _ = dense.encode(loaded, [q["text"] for q in small], spec["query_prompt"], 16)
    ranked = pairtest.rank(
        pairtest.matrix_scores(asked, docs),
        len(small),
        np.array([q["a"] for q in small]),
        np.array([q["b"] for q in small]),
        config["top"],
    )
    rows = pairtest.outcomes(small, ranked, config["top"])
    found = Counter(r["outcome"] for r in rows)
    print(
        f"check {model} ({record['dimension']} dims, {record['device']}, {seconds} s,"
        f" {cut} of {len(sample)} units truncated): {len(small)} queries {dict(found)}"
    )


COMMANDS = {
    "fetch": cmd_fetch,
    "check-parse": cmd_check_parse,
    "check-tables": cmd_check_tables,
    "check-toc": cmd_check_toc,
    "lock-hashes": cmd_lock_hashes,
    "census": cmd_census,
    "pairs-build": cmd_pairs_build,
    "pairs-embed": cmd_pairs_embed,
    "pairs-run": cmd_pairs_run,
    "pairs-check": cmd_pairs_check,
    "manifest": cmd_manifest,
    "retrieve": cmd_retrieve,
    "evaluate": cmd_evaluate,
}


def parser() -> argparse.ArgumentParser:
    """The ``ir`` parser: a subcommand per entry of ``COMMANDS``, plus ``status`` and ``queue``."""
    found = argparse.ArgumentParser(prog="ir", description=__doc__)
    sub = found.add_subparsers(dest="command", required=True)
    for name in COMMANDS:
        sub.add_parser(name).add_argument("run_id")
    sub.add_parser("status")
    sub.add_parser("gpu-resume", help="start every pending gpu-run branch (GPU switch on)")
    queue = sub.add_parser("queue", help="run gpu/queue/<name>.yaml (docs/GPU_RUNNER.md)")
    queue.add_argument("name", nargs="?")
    queue.add_argument("--branch", help="gpu-run/<queue>/<id>: the queue comes from the branch")
    queue.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=None)
    queue.add_argument("--hosted", action="store_true", help="no GPU check (GitHub-hosted)")
    return found


def main(argv: list[str] | None = None) -> None:
    args = parser().parse_args(argv)
    if args.command == "status":
        cmd_status()
    elif args.command == "queue":
        cmd_queue(args.name, args.dry_run, args.hosted, args.branch)
    elif args.command == "gpu-resume":
        cmd_gpu_resume()
    else:
        COMMANDS[args.command](args.run_id)
