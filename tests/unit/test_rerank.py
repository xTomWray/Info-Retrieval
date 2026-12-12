"""E2-rerank on test_pairtest's toy corpus with a stand-in cross-encoder (no model)."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from tests.unit.test_pairtest import words, workdir  # noqa: F401 (fixtures)
from tests.unit.test_resolver import test_stage_end_to_end as resolver_stage

from info_retrieval import cli, rerank


def test_reorder_takes_the_best_window_and_keeps_ties() -> None:
    owners = np.array([0, 0, 1, 2, 2])
    windows = ["a b", "c d", "x", "a", "q"]

    def scorer(pairs: list[tuple[str, str]]) -> np.ndarray:
        return np.array([len(set(q.split()) & set(w.split())) for q, w in pairs], dtype=float)

    order, scores = rerank.reorder(np.array([[1, 0, 2]]), owners, windows, ["c d a"], scorer)
    assert order.tolist() == [[0, 2, 1]] and scores[0].tolist() == [2.0, 1.0, 0.0]
    ranked = rerank.ranked_from(order, scores, np.array([2]), np.array([5]))
    assert ranked["a_rank"].tolist() == [2] and ranked["b_rank"].tolist() == [10**9]


def test_rerank_stage_end_to_end(workdir: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    resolver_stage(workdir)  # builds E2's queries and writes the resolver's params
    params = yaml.safe_load((workdir / "params.yaml").read_text())
    params["rerank"] = {
        **{k: params["resolver"][k] for k in ("retrieval", "near", "window", "control")},
        "depth": 5,
        "resolver_k": 3,
        "splits": ["dev", "held_out"],
        "models": {
            "toy": {"model": "toy/reranker", "revision": None, "max_tokens": 64, "budget": 64}
        },
    }
    (workdir / "params.yaml").write_text(yaml.safe_dump(params))

    def overlap(_model: Any, pairs: list[tuple[str, str]], *_: Any) -> np.ndarray:
        return np.array([len(set(q.split()) & set(w.split())) for q, w in pairs], dtype=float)

    monkeypatch.setattr(
        rerank, "load", lambda spec: (None, {"model": spec["model"], "revision": "r"})
    )
    monkeypatch.setenv("IR_SCRATCH", str(workdir / "scratch"))
    monkeypatch.setattr(rerank, "score", overlap)
    cli.main(["pairs-rerank", "toy"])
    metrics = json.loads((workdir / "results/e2_rerank/toy/metrics.json").read_text())
    assert set(metrics["pair_test"]) == {"rerank", "bm25"}
    assert set(metrics["resolver"]) == {"rerank", "bm25"}
    assert rerank.headline(metrics).startswith("rerank: content=")
    assert rerank.status_rows("x")[0][0] == "e2_rerank/toy"


def test_score_shards_resume_and_keep_order(tmp_path: Path) -> None:
    calls: list[int] = []

    class Model:
        def predict(self, pairs: list[tuple[str, str]], **_: Any) -> list[float]:
            calls.append(len(pairs))
            return [float(len(q) + len(w)) for q, w in pairs]

    pairs = [("aaaa", "b"), ("a", "b"), ("aa", "bbbbbb")] * 3
    want = [5.0, 2.0, 8.0] * 3
    found = rerank.score(Model(), pairs, budget=4, folder=tmp_path, shard=4, probe=3)
    assert found.tolist() == want and len(list(tmp_path.glob("*.npy"))) == 3
    assert max(calls) <= 4  # rows x longest (1-2 "tokens" each) within the budget
    calls.clear()
    assert (
        rerank.score(Model(), pairs, budget=4, folder=tmp_path, shard=4, probe=0).tolist() == want
    )
    assert calls == []  # every shard read back, nothing scored again
