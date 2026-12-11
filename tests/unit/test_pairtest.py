"""E2 pair test: pairs -> queries, ranking, measures, on a synthetic corpus."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from info_retrieval import cli, pairtest

BASE = (
    "The UE shall start timer T3510 and send a REGISTRATION REQUEST message to the network "
    "as specified in clause 5.5.1.2.2 of this specification with the value of 15 seconds "
    "before entering the state 5GMM-REGISTERED-INITIATED for the procedure. Upon expiry the "
    "UE shall abort the procedure and enter the state 5GMM-DEREGISTERED with cause #11 and "
    "remember the attempt counter for the tracking area of the cell it is camped on"
)
FILLER = (
    "The network shall accept the request and allocate a new identity for the subscriber "
    "unless the subscription does not allow the service in the current area of the network "
    "and then the procedure is stopped and the counter is reset by the entity in charge "
)
CONFIG: dict[str, Any] = {
    "source": "nas_specs",
    "pairs": "minimal_pairs.jsonl",
    "min_tokens": 20,
    "windows": [12, 24, 48],
    "primary_window": 24,
    "cap_per_group": 3,
    "top": 100,
    "bootstrap": {"samples": 200, "seed": 7},
    "failures": 5,
    "rrf_k": 60,
    "retrievers": {
        "bm25_nostem": {
            "kind": "bm25",
            "k1": 0.9,
            "b": 0.75,
            "method": "lucene",
            "stopwords": None,
            "stemmer": None,
        },
        "rrf": {"kind": "hybrid", "of": ["bm25_nostem", "bm25_nostem"]},
    },
    "runs": {
        "bm25_nostem__plain": {"retriever": "bm25_nostem", "units": "plain"},
        "bm25_nostem__addressed": {"retriever": "bm25_nostem", "units": "addressed"},
    },
    "gpu_runs": {},
    "hybrid_runs": {"rrf__plain": {"retriever": "rrf", "units": "plain"}},
}


def clause(spec: str, version: str, number: str, text: str) -> dict[str, str]:
    return {
        "_id": f"{spec}@{version}#{number}",
        "spec": spec,
        "version": version,
        "clause": number,
        "title": f"Title of {number}",
        "text": text,
    }


CLAUSES = [
    clause("24.501", "15.7.0", "5.1", BASE),
    # release aligned, number substitution
    clause("24.501", "16.15.0", "5.1", BASE.replace("15 seconds", "30 seconds")),
    # release aligned, "not" added
    clause("24.501", "15.7.0", "5.2", FILLER + BASE),
    clause(
        "24.501", "16.15.0", "5.2", FILLER + BASE.replace("UE shall abort", "UE shall not abort")
    ),
    # scope: the timer changes
    clause("24.501", "15.7.0", "6.1", BASE.replace("T3510", "T3511")),
    # spec, same release: a non-strict identifier changes (registered only)
    clause("24.301", "15.8.0", "5.1", BASE.replace("REGISTRATION REQUEST", "ATTACH REQUEST")),
    # release aligned, a number inserted (strict, not a substitution)
    clause("24.501", "15.7.0", "7.1", FILLER + BASE),
    clause(
        "24.501", "16.15.0", "7.1", FILLER + BASE.replace("of 15 seconds", "of 15 or 5 seconds")
    ),
    *[
        clause("24.501", "15.7.0", f"9.{n}", f"Filler clause {n} " + FILLER * (1 + n % 3))
        for n in range(12)
    ],
]
PAIRS = [
    ("24.501@15.7.0#5.1", "24.501@16.15.0#5.1", "RELEASE_aligned", True),
    ("24.501@15.7.0#5.2", "24.501@16.15.0#5.2", "RELEASE_aligned", True),
    ("24.501@15.7.0#5.1", "24.501@15.7.0#6.1", "SCOPE", True),
    ("24.301@15.8.0#5.1", "24.501@15.7.0#5.1", "SPEC", False),
    ("24.501@15.7.0#7.1", "24.501@16.15.0#7.1", "RELEASE_aligned", False),
]


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data/nas_specs").mkdir(parents=True)
    with (tmp_path / "data/nas_specs/corpus.jsonl").open("w") as handle:
        handle.writelines(json.dumps(c) + "\n" for c in CLAUSES)
    with (tmp_path / "minimal_pairs.jsonl").open("w") as handle:
        for a, b, axis, minimal in PAIRS:
            row = {"a": a, "b": b, "axis": axis, "kind": "clause", "minimal": minimal}
            handle.write(json.dumps(row | {"sim": 0.95, "classes": {}}) + "\n")
    (tmp_path / "params.yaml").write_text(yaml.safe_dump({"pairs": CONFIG, "runs": {}}))
    return tmp_path


def built(workdir: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cli.main(["pairs-build", "e2_pair_test"])
    out = workdir / "results/e2_pair_test"
    queries = [json.loads(line) for line in (out / "queries.jsonl").open()]
    return queries, json.loads((out / "pairs.json").read_text())


def test_tiers_classes_and_strata(workdir: Path) -> None:
    queries, summary = built(workdir)
    pairs = {q["pair"]: (q["tier"], q["class"], q["stratum"]) for q in queries}
    assert pairs == {
        "24.501@15.7.0#5.1|24.501@16.15.0#5.1": ("primary", "number", "RELEASE_aligned"),
        "24.501@15.7.0#5.2|24.501@16.15.0#5.2": ("primary", "modal", "RELEASE_aligned"),
        "24.501@15.7.0#5.1|24.501@15.7.0#6.1": ("primary", "identifier", "SCOPE"),
        "24.301@15.8.0#5.1|24.501@15.7.0#5.1": ("registered_only", "identifier", "SPEC"),
        "24.501@15.7.0#7.1|24.501@16.15.0#7.1": ("strict_only", "number", "RELEASE_aligned"),
    }
    assert summary["units"] == len(CLAUSES)
    assert summary["tiers"]["primary"]["pairs_with_queries"] == 3
    # every pair here is one group (they share 24.501@15.7.0#5.1) except the 5.2 and 7.1 pairs
    assert summary["tiers"]["primary"]["groups"] == 2


def test_queries_are_mechanical_windows(workdir: Path) -> None:
    queries, summary = built(workdir)
    number = [q for q in queries if q["pair"].endswith("16.15.0#5.1") and q["W"] == 24]
    content = {q["gold"]: q["text"] for q in number if q["type"] == "content"}
    assert "15 seconds" in content["a"] and "30" not in content["a"].split()
    assert "30 seconds" in content["b"] and "15" not in content["b"].split()
    assert len(content["a"].split()) >= 20  # 24 tokens, as printed in the text
    shared = [q["text"] for q in number if q["type"] == "ambiguous"]
    assert len(shared) == 1 and "15" not in shared[0].split() and "30" not in shared[0].split()
    address = {(q["type"], q["gold"]): q["text"] for q in number if q["type"].startswith("addr")}
    assert address[("address_version", "a")] == f"TS 24.501 version 15.7.0 {shared[0]}"
    assert address[("address_release", "b")] == f"Release 16 {shared[0]}"
    assert ("address_clause", "a") not in address  # the clause number does not distinguish
    assert address[("address_primary", "a")] == address[("address_version", "a")]
    scope = [q for q in queries if q["stratum"] == "SCOPE" and q["type"] == "address_primary"]
    assert scope and all(q["cue"] == "clause" for q in scope)
    # W 48 is longer than nothing here, but the cues that do not distinguish are counted
    dropped = summary["tiers"]["primary"]["dropped"]
    assert dropped["W24 cue clause: does not distinguish"] == 2
    assert set(summary["tiers"]["strict_only"]["queries"]) <= {
        f"W24/{t}" for t in ["content", "ambiguous", *pairtest.TYPES]
    }


def test_content_window_rules() -> None:
    unit = {"text": " ".join(f"w{i}" for i in range(30))}
    unit["tokens"] = pairtest.census.tokenize(unit["text"])
    twin = {"text": unit["text"].replace("w29", "x29")}
    twin["tokens"] = pairtest.census.tokenize(twin["text"])
    assert pairtest.content_window(unit, twin, (29, 30), 48) == (None, "short")
    text, _ = pairtest.content_window(unit, twin, (29, 30), 12)
    assert text is not None and text.split() == [f"w{i}" for i in range(18, 30)]  # shifted in
    same, reason = pairtest.content_window(unit, unit, (5, 6), 12)
    assert same is None and reason == "window also in twin"


def test_bm25_end_to_end_and_status(workdir: Path) -> None:
    built(workdir)
    for name in ("bm25_nostem__plain", "bm25_nostem__addressed", "rrf__plain"):
        cli.main(["pairs-run", name])
    out = workdir / "results/e2_pair_test"
    plain = json.loads((out / "bm25_nostem__plain/metrics.json").read_text())
    cells = plain["results"]["primary"]["W24"]
    content = [cells["content"][s]["overall"] for s in ("dev", "held_out")]
    assert sum(c["n_queries"] for c in content) == 6
    # a verbatim window holding the gold's own number ranks the gold first
    assert all(c["pairwise"] == 1.0 for c in content if c["n_queries"])
    addressed = json.loads((out / "bm25_nostem__addressed/metrics.json").read_text())
    for found in (plain, addressed):
        cell = found["results"]["primary"]["W24"]["ambiguous"]
        assert sum(cell[s]["overall"]["n_pairs"] for s in ("dev", "held_out")) == 3
    assert (out / "rrf__plain/rankings.npz").exists()
    failures = [json.loads(x) for x in (out / "bm25_nostem__plain/failures_sample.jsonl").open()]
    assert all(len(f["query"]) <= 200 and f["outcome"] != "correct" for f in failures)
    rows = cli._pair_rows("registered", None)
    assert [r[0] for r in rows[:3]] == [
        "e2_pair_test/bm25_nostem__addressed",
        "e2_pair_test/bm25_nostem__plain",
        "e2_pair_test/rrf__plain",
    ]


def test_outcomes_ties_and_absence() -> None:
    queries = [
        {"qid": i, "gold": g, "pair": p, "a": 0, "b": 1}
        for i, (g, p) in enumerate([("a", "x"), ("b", "x"), ("a", "y"), ("a", "z")])
    ]
    ranked = {
        "a_rank": np.array([1, 1, 150, 3]),
        "b_rank": np.array([2, 2, 200, 3]),
        "a_score": np.array([2.0, 2.0, 0.1, 1.0]),
        "b_score": np.array([1.0, 1.0, 0.05, 1.0]),
    }
    found = [r["outcome"] for r in pairtest.outcomes(queries, ranked, 100)]
    assert found == ["correct", "wrong", "both_absent", "tie"]
    cell = pairtest._cell(queries, pairtest.outcomes(queries, ranked, 100), None)
    assert cell["pairwise"] == 0.25 and cell["ties"] == 0.25 and cell["both_absent"] == 0.25
    assert cell["n_paired"] == 1 and cell["paired"] == 0.0  # pair x: one direction wrong


def test_rank_is_pessimistic_and_fusion_adds_reciprocal_ranks() -> None:
    scores = np.array([[3.0, 3.0, 1.0], [0.0, 2.0, 5.0]])
    ranked = pairtest.rank(lambda lo, hi: scores[lo:hi], 2, np.array([0, 0]), np.array([1, 2]), 2)
    assert ranked["a_rank"].tolist() == [2, 3] and ranked["b_rank"].tolist() == [2, 1]
    assert ranked["top"].tolist() == [[0, 1], [2, 1]]
    fused = pairtest.fuse([ranked, ranked], 3, 60, 2)(0, 2)
    assert fused[0, 0] == pytest.approx(2 / 61) and fused[0, 2] == 0.0


def test_bootstrap_is_shared_across_configurations_and_hypotheses_read_it() -> None:
    ci = {"samples": 500, "seed": 3}
    good = {f"p{i}": [True, True] for i in range(40)}
    bad = {f"p{i}": [i % 2 == 0, False] for i in range(40)}
    one = pairtest.bootstrap(good, ci, keep=True)
    two = pairtest.bootstrap(bad, ci, keep=True)
    assert one["pairwise_ci"] == [1.0, 1.0] and two["paired_ci"] == [0.0, 0.0]

    def metrics(kind: str, address: dict[str, Any], content: dict[str, Any]) -> dict[str, Any]:
        reps = {"address_primary_RELEASE_aligned": address, "content_overall": content}
        return {"config": {"kind": kind}, "results": {"replicates": reps}}

    found = {
        "bm25_stem__plain": metrics("bm25", two["replicates"], one["replicates"]),
        "bm25_stem__addressed": metrics("bm25", one["replicates"], one["replicates"]),
        "dense__plain": metrics("dense", two["replicates"], two["replicates"]),
    }
    readings = pairtest.hypotheses(found)
    assert readings["H1"]["bm25_stem"]["reading"] == "supported"
    assert readings["H2"]["bm25_stem"]["reading"] == "supported"
    assert readings["H3"]["dense"]["reading"] == "supported"
    assert "bm25_stem" not in readings["H3"]


def test_texts_and_header() -> None:
    unit = {
        "spec": "24.501",
        "version": "16.15.0",
        "release": 16,
        "clause": "5.3.20.2",
        "title": "General",
        "text": "Body.",
    }
    assert pairtest.texts([unit], "addressed") == [
        "TS 24.501 version 16.15.0 (Release 16) clause 5.3.20.2 General\nBody."
    ]
    assert pairtest.texts([unit], "plain") == ["Body."]
    with pytest.raises(ValueError):
        pairtest.texts([unit], "other")
