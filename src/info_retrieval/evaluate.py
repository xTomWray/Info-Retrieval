"""Score a run against qrels with ir-measures (trec_eval underneath)."""

import ir_measures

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
