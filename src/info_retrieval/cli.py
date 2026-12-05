"""Command-line entry point. Each pipeline stage in dvc.yaml calls one subcommand.

Commands print a few lines at most; full records go to files under results/.
"""

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

import yaml

from info_retrieval import bm25, collection, hashing, provenance, sources, specdoc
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
        if path.stem.endswith("_parse_check"):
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
    for name in ("fetch", "check-parse", "manifest", "retrieve", "evaluate"):
        sub.add_parser(name).add_argument("run_id")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    if args.command == "status":
        cmd_status()
    else:
        {
            "fetch": cmd_fetch,
            "check-parse": cmd_check_parse,
            "manifest": cmd_manifest,
            "retrieve": cmd_retrieve,
            "evaluate": cmd_evaluate,
        }[args.command](args.run_id)
