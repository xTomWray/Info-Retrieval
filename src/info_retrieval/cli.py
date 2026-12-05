"""Command-line entry point. Each pipeline stage in dvc.yaml calls one subcommand.

Commands print a few lines at most; full records go to files under results/.
"""

import argparse
import hashlib
import io
import json
import statistics
import subprocess
import zipfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from info_retrieval import bm25, collection, hashing, provenance, sources, specdoc, tables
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


def _table_type(record: dict[str, Any]) -> str:
    """Sample stratum of a table record (a fixed, mechanical rule on its structure and title)."""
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


def _before(record: dict[str, Any]) -> str:
    """The pre-PR rendering of a table, emulated from its grid: python-docx's repeated-cell
    rows with adjacent identical cell texts collapsed into one."""
    lines = []
    for row in tables._grid(record):
        kept: list[str] = []
        for value in row:
            if not kept or value != kept[-1]:
                kept.append(value)
        lines.append("| " + " | ".join(kept) + " |")
    return "\n".join(lines)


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
                "tiling": sum(1 for r in mine if r["tiles"]),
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
    picks: dict[str, list[dict[str, Any]]] = {}
    for record in sorted(records, key=lambda r: hashlib.sha256(r["_id"].encode()).hexdigest()):
        group = picks.setdefault(_table_type(record), [])
        if (
            len(group) < config["sample"]["per_type"]
            or record["_id"] in config["sample"]["include"]
        ):
            group.append(record)
    sample = config["sample"]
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
            }
            if record["_id"] in sample["include"]:
                row["rendered_before"] = _before(record)[: sample["chars"]]
            rows.append(row)
    with (RESULTS / "sources" / f"{name}_table_sample.jsonl").open("w", encoding="utf-8") as out:
        out.writelines(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)


def _summary(values: list[float]) -> dict[str, float]:
    ordered = sorted(values) or [0.0]
    return {
        "median": round(statistics.median(ordered), 1),
        "p95": round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))], 1),
        "total": round(sum(ordered), 1),
    }


def _scores(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Table-level Success@1/@5, MRR@10 and the answerable-from-unit rate of probe rows."""
    n = len(rows) or 1
    return {
        "probes": len(rows),
        "Success@1": round(sum(r["rank"] == 1 for r in rows) / n, 4),
        "Success@5": round(sum(r["rank"] <= 5 for r in rows) / n, 4),
        "MRR@10": round(sum(1 / r["rank"] for r in rows if r["rank"] <= 10) / n, 4),
        "answerable": round(sum(r["answerable"] for r in rows) / n, 4),
    }


def cmd_eval_tables(name: str) -> None:
    """Fixed table metrics of experiments/p2_table_extraction.yaml for the current
    configuration (params ``tables``): structure, cell-lookup probes with BM25 over the
    retrieval units, near-identical tables, cost and the locator round trip, by split."""
    config = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["tables"]
    data = Path("data") / name
    records = _jsonl(data / "tables.jsonl")
    summaries = json.loads((data / "source.json").read_text(encoding="utf-8"))["documents"]
    check = json.loads((RESULTS / "sources" / f"{name}_table_check.json").read_text("utf-8"))
    split_of = {d: s for s in ("dev", "held_out") for d in config["split"][s]}

    def split(key: str) -> str:
        return split_of.get(key, "extra_held_out")

    titles = {c["_id"]: c["title"] for c in _jsonl(data / "corpus.jsonl")}
    units = tables.units(records, config["render"], titles)
    owner = {unit: table for unit, table, _ in units}
    text = {unit: body for unit, _, body in units}
    found, skipped = tables.probes(records)
    cap = config["probes_per_document"]
    probes: list[dict[str, Any]] = []
    for key in sorted({p["document"] for p in found}):
        ours = [p for p in found if p["document"] == key]
        probes += sorted(ours, key=lambda p: hashlib.sha256(p["qid"].encode()).hexdigest())[:cap]
    twins = tables.near_duplicates(records, config["near_duplicate_share"])
    corpus = {u: body for u, _, body in units}

    def score(question: Callable[[dict[str, Any]], str]) -> list[dict[str, Any]]:
        run = bm25.retrieve(corpus, {p["qid"]: question(p) for p in probes}, k=50, **config["bm25"])
        rows = []
        for probe in probes:
            ranked = sorted(run.get(probe["qid"], {}).items(), key=lambda x: (-x[1], x[0]))
            order: list[str] = []
            for unit, _ in ranked:
                if owner[unit] not in order:
                    order.append(owner[unit])
            rank = order.index(probe["table"]) + 1 if probe["table"] in order else 10**6
            dups: dict[str, float] = twins.get(probe["table"], {})
            dup_rank = min((order.index(t) + 1 for t in dups if t in order), default=10**6)
            rows.append(
                {
                    **probe,
                    "rank": rank,
                    "top": order[0] if order else None,
                    "answerable": bool(ranked) and tables.answerable(probe, text[ranked[0][0]]),
                    "twin": bool(dups),
                    "identical_twin": 1.0 in dups.values(),
                    "twin_on_top": bool(order) and order[0] in dups,
                    "gold_above_twin": rank < dup_rank,
                }
            )
        return rows

    rows = score(lambda p: p["text"])
    # Correction C1 of the ledger: the same questions qualified with the document's address.
    addressed = score(lambda p: f"TS {p['document'].replace('@', ' version ')} {p['text']}")

    cost: dict[str, list[float]] = {}
    for unit, table in owner.items():
        cost.setdefault(table, []).append(len(text[unit]))
    by_doc = {f"{d['spec']}@{d['version']}": d for d in summaries}
    roundtrip: dict[str, list[bool]] = {}
    for key, summary in sorted(by_doc.items()):
        cells = [
            (r, c)
            for r in records
            if f"{r['spec']}@{r['version']}" == key and r["parser"] == "docx"
            for c in r["cells"]
        ]
        cells.sort(
            key=lambda rc: hashlib.sha256(
                f"{rc[0]['_id']}/r{rc[1]['row']}c{rc[1]['col']}".encode()
            ).hexdigest()
        )
        chosen = cells[: config["roundtrip_cells"]]
        if not chosen:
            continue
        file = chosen[0][0]["source"]["file"]
        zipped = data / "raw" / summary["origin"].rsplit("/", 1)[1]
        raw = (
            zipfile.ZipFile(zipped).read(file)
            if zipped.suffix == ".zip"
            else (data / "raw" / "mirror" / file).read_bytes()
        )
        assert tables.sha256(raw) == chosen[0][0]["source"]["sha256"]
        got = specdoc.read_cells(
            io.BytesIO(raw), [(r["locator"]["table_index"], c["row"], c["col"]) for r, c in chosen]
        )
        roundtrip[key] = [g == c["text"] for g, (_, c) in zip(got, chosen, strict=True)]
    report: dict[str, Any] = {
        "config": config,
        "skipped_probe_candidates": dict(sorted(skipped.items())),
        "splits": {},
    }
    for name_ in ("dev", "held_out", "extra_held_out"):
        mine = [r for r in records if split(f"{r['spec']}@{r['version']}") == name_]
        docs = sorted({f"{r['spec']}@{r['version']}" for r in mine})
        if not docs:
            continue
        probe_rows = [r for r in rows if split(r["document"]) == name_]
        twin_rows = [r for r in probe_rows if r["twin"]]
        qualified = [r for r in addressed if split(r["document"]) == name_]
        qualified_twins = [r for r in qualified if r["twin"]]
        trips = [t for d in docs for t in roundtrip.get(d, [])]
        report["splits"][name_] = {
            "documents": docs,
            "structure": {
                "tables": len(mine),
                "tiles": round(sum(r["tiles"] for r in mine) / max(len(mine), 1), 4),
                "header_found": round(
                    sum(bool(r["header_rows"]) for r in mine) / max(len(mine), 1), 4
                ),
                "nested": sum(1 for r in mine if r["parent"]),
                "captions_bound": all(
                    check["documents"][d]["passes"]["captions_bound"] for d in docs
                ),
                "references_resolve": all(
                    check["documents"][d]["passes"]["references_resolve"] for d in docs
                ),
                "lenient_captions_bound": not any(
                    check["documents"][d]["binding_failures"]["total"] for d in docs
                ),
                "lenient_references_resolve": all(
                    check["documents"][d]["references"]["lenient_share"]
                    >= check["rule"]["min_reference_share"]
                    for d in docs
                ),
                "reference_share": {d: check["documents"][d]["references"]["share"] for d in docs},
                "not_tiling": _capped(
                    [{"_id": r["_id"], **tables.faults(r)} for r in mine if not r["tiles"]], 20
                ),
            },
            "probes": _scores(probe_rows),
            "near_identical": {
                **_scores(twin_rows),
                "twin_on_top": round(
                    sum(r["twin_on_top"] for r in twin_rows) / max(len(twin_rows), 1), 4
                ),
                "gold_above_twin": round(
                    sum(r["gold_above_twin"] for r in twin_rows) / max(len(twin_rows), 1), 4
                ),
                "identical_twin": sum(r["identical_twin"] for r in twin_rows),
            },
            "addressed_probes": _scores(qualified),
            "addressed_near_identical": {
                **_scores(qualified_twins),
                "gold_above_twin": round(
                    sum(r["gold_above_twin"] for r in qualified_twins)
                    / max(len(qualified_twins), 1),
                    4,
                ),
            },
            "cost": _summary([sum(cost[r["_id"]]) for r in mine if r["_id"] in cost]),
            "roundtrip": round(sum(trips) / max(len(trips), 1), 4),
            "failures": _capped(
                [
                    {k: r[k] for k in ("qid", "text", "rank", "top", "answerable")}
                    for r in sorted(probe_rows, key=lambda r: r["qid"])
                    if r["rank"] > 1 or not r["answerable"]
                ],
                25,
            ),
        }
        print(f"{name_}: {report['splits'][name_]['probes']}")
    _write_json(RESULTS / "sources" / f"{name}_table_eval.json", report)


def cmd_manifest(run_id: str) -> None:
    data = Path(load_run_params(run_id)["data"])
    manifest = hashing.build_manifest(data)
    _write_json(RESULTS / run_id / "manifest.json", manifest)
    print(f"{run_id}: manifest of {len(manifest)} files, {hashing.sha256_json(manifest)[:12]}")


def cmd_retrieve(run_id: str) -> None:
    params = load_run_params(run_id)
    data = Path(params["data"])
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


def status_rows() -> list[tuple[str, str, str, str]]:
    runnable: dict[str, Any] = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["runs"]
    ids = sorted({p.stem for p in EXPERIMENTS.glob("*.yaml")} | set(runnable))
    stale = _stale_stages()
    rows = []
    for run_id in ids:
        spec = load_spec(run_id)
        metrics_path = RESULTS / run_id / "metrics.json"
        if run_id not in runnable:
            state, headline = "no pipeline", str(spec.get("decision_rule", ""))
        elif not metrics_path.exists():
            state, headline = "not run", str(spec.get("decision_rule", ""))
        else:
            state = "unknown" if stale is None else ("stale" if run_id in stale else "up to date")
            metrics: dict[str, float] = json.loads(metrics_path.read_text(encoding="utf-8"))["test"]
            headline = "  ".join(f"{m}={v:.4f}" for m, v in metrics.items())
        rows.append((run_id, str(spec.get("status", "unregistered")), state, headline))
    return rows


def cmd_status() -> None:
    for path in sorted((RESULTS / "sources").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if path.stem.endswith("_table_eval"):
            dev = record["splits"].get("dev", {}).get("probes", {})
            print(
                f"table eval {path.stem}: dev MRR@10 {dev.get('MRR@10')},"
                f" answerable {dev.get('answerable')}"
            )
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


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="ir", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    commands = (
        "fetch",
        "check-parse",
        "check-tables",
        "eval-tables",
        "manifest",
        "retrieve",
        "evaluate",
    )
    for name in commands:
        sub.add_parser(name).add_argument("run_id")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    if args.command == "status":
        cmd_status()
    else:
        {
            "fetch": cmd_fetch,
            "check-parse": cmd_check_parse,
            "check-tables": cmd_check_tables,
            "eval-tables": cmd_eval_tables,
            "manifest": cmd_manifest,
            "retrieve": cmd_retrieve,
            "evaluate": cmd_evaluate,
        }[args.command](args.run_id)
