"""Score a run against qrels with ir-measures (trec_eval underneath)."""

import json
from pathlib import Path

import ir_measures

from info_retrieval import collection, layout
from info_retrieval.collection import Qrels, Run


def evaluate(
    qrels: Qrels, run: Run, measures: list[str]
) -> tuple[dict[str, float], list[dict[str, object]]]:
    """Return aggregate scores and one per-query record per measure."""
    parsed = [ir_measures.parse_measure(m) for m in measures]
    aggregate = {
        str(m): round(float(v), 6)
        for m, v in ir_measures.calc_aggregate(parsed, qrels, run).items()
    }
    per_query = [
        {"query_id": r.query_id, "measure": str(r.measure), "value": round(float(r.value), 6)}
        for r in ir_measures.iter_calc(parsed, qrels, run)
    ]
    per_query.sort(key=lambda r: (str(r["query_id"]), str(r["measure"])))
    return aggregate, per_query


def evaluate_stage(run_id: str) -> None:
    """Score the run on every split: ``qrels.tsv`` is ``test``, ``qrels_<name>.tsv`` is <name>."""
    params = layout.load_run_params(run_id)
    out = layout.RESULTS / run_id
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
    layout.write_json(out / "metrics.json", metrics)
