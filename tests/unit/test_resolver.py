"""E3 resolver on hand-made units (no specification text)."""

import json
from pathlib import Path
from typing import Any

import yaml
from tests.unit.test_pairtest import CONFIG, clause, words, workdir  # noqa: F401 (fixtures)

from info_retrieval import census, cli, resolver

BODY = (
    "When the timer expires the UE shall {m} start the registration procedure again and "
    "the network shall release the connection after {n} seconds unless the AMF has sent "
    "a reject message with cause value five to the UE in the meantime as described"
)


def unit(uid: str, text: str) -> dict[str, Any]:
    spec_version, clause = uid.split("#")
    spec, version = spec_version.split("@")
    return {
        "id": uid,
        "spec": spec,
        "version": version,
        "release": int(version.split(".")[0]),
        "clause": clause,
        "number": clause,
        "kind": "clause",
        "text": text,
        "tokens": census.tokenize(text),
    }


A = unit("24.501@16.9.0#5.5.1", BODY.format(m="not", n="10"))
B = unit("24.501@17.6.0#5.5.1", BODY.format(m="", n="10"))
C = unit("24.501@18.2.0#5.5.1", BODY.format(m="", n="10"))
OTHER = unit("24.301@17.1.0#6.2", "Completely different text about bearer contexts " * 4)


def test_parser_forms() -> None:
    found = {(f, v) for f, v, _ in resolver.parse("TS 24.501 version 17.6.0 clause 5.5.1.2")}
    assert {("spec", "24.501"), ("version", "17.6.0"), ("clause", "5.5.1.2")} <= found
    assert ("version", "5.5.1") not in found
    for text in ("Release 17", "Rel-17", "rel 17", "Rel.17", "Rel17", "R17"):
        assert ("release", "17") in {(f, v) for f, v, _ in resolver.parse(text)}, text
    assert ("version", "17.6.0") in {(f, v) for f, v, _ in resolver.parse("V17.6.0")}
    assert ("clause", "A.2") in {(f, v) for f, v, _ in resolver.parse("subclause A.2")}
    assert ("clause", "5.5.1") in {(f, v) for f, v, _ in resolver.parse("§5.5.1")}


def test_address_picks_the_member() -> None:
    d = resolver.resolve("TS 24.501 version 17.6.0 the UE shall start", [A, B, OTHER])
    assert d["decision"] == "single" and d["addresses"] == [B["id"]] and d["rule"] == "address"
    d = resolver.resolve("Release 16 the UE shall start", [B, A])
    assert d["addresses"] == [A["id"]]


def test_diff_tokens_pick_the_member() -> None:
    d = resolver.resolve("the UE shall not start the registration procedure", [B, A])
    assert d["decision"] == "single" and d["addresses"] == [A["id"]] and d["rule"] == "diff"
    # the side without "not" wins on the bigram across the gap; B and C are identical
    d = resolver.resolve("the UE shall start the registration procedure", [A, B, C])
    assert d["decision"] == "ambiguous" and set(d["addresses"]) == {B["id"], C["id"]}
    assert d["diff"]["class"] == "identical_text"
    row = resolver.outcome(
        {"qid": 0, "pair": "p", "set": "e2", "type": "content", "a": 0, "b": 1, "gold": "b"},
        d,
        [0, 1, 2],
        [A, B, C],
    )
    assert row["side_correct"] and not row["chosen"] and row["gold_in_family"]


def test_ambiguous_with_classified_difference() -> None:
    d = resolver.resolve("the network shall release the connection", [A, B, C])
    assert d["decision"] == "ambiguous" and set(d["addresses"]) == {A["id"], B["id"], C["id"]}
    assert d["diff"]["class"] == "MODAL" and d["diff"]["address_fields"] == ["release", "version"]
    d = resolver.resolve("the network shall release the connection", [B, C])
    assert d["diff"]["class"] == "identical_text"
    # A's "not" beats B and C, which are identical to each other: both survive the other query
    d = resolver.resolve("TS 24.501 the UE shall start the registration procedure", [B, A, C])
    assert d["decision"] == "ambiguous"


def test_unique_none_and_quoted_mentions() -> None:
    assert resolver.resolve("bearer contexts", [OTHER, A])["rule"] == "unique"
    assert resolver.resolve("anything", [])["decision"] == "none"
    quoting = unit("24.501@17.6.0#5.5.2", BODY.format(m="", n="10") + " see clause 5.5.1")
    other = unit("24.501@16.9.0#5.5.2", BODY.format(m="", n="10") + " see clause 5.5.1")
    d = resolver.resolve("clause 5.5.1 the network shall release", [quoting, other])
    assert d["decision"] == "ambiguous" and d["quoted"] >= 1


def test_control_queries_and_outcomes() -> None:
    units = [A, B, OTHER]
    made = resolver.control_queries(units, {0, 1}, 10, 12, 5)
    assert [q["type"] for q in made] == ["content", "ambiguous", "address_version"]
    assert made[0]["qid"] == 5 and made[2]["text"].startswith("TS 24.301 version 17.1.0 ")
    d = resolver.resolve(made[0]["text"], [OTHER])
    row = resolver.outcome(made[0], d, [2], units)
    assert row["chosen"] and not row["harm"] and not row["false_ambiguity"]
    q = {"qid": 0, "pair": "p", "set": "e2", "type": "ambiguous", "a": 0, "b": 1, "gold": None}
    row = resolver.outcome(q, resolver.resolve("the network shall", [A, B]), [0, 1], units)
    assert row["flagged_both"] and row["both_in_top"]


def test_measure_and_expectations() -> None:
    units = [A, B, OTHER]
    qs = [
        {
            "qid": 0,
            "pair": "p",
            "set": "e2",
            "type": "content",
            "a": 0,
            "b": 1,
            "gold": "a",
            "split": "dev",
            "stratum": "RELEASE_aligned",
            "class": "modal",
        },
        {
            "qid": 1,
            "pair": "p",
            "set": "e2",
            "type": "address_primary",
            "a": 0,
            "b": 1,
            "gold": "b",
            "split": "dev",
            "stratum": "RELEASE_aligned",
            "class": "modal",
        },
    ]
    rows = [
        resolver.outcome(qs[0], resolver.resolve("shall not start", [B, A]), [1, 0], units),
        resolver.outcome(qs[1], resolver.resolve("version 17.6.0 shall", [A, B]), [0, 1], units),
    ]
    found = resolver.measure(qs, rows, {"samples": 50, "seed": 1})
    cell = found["e2"]["dev"]["content"]["gold_in_top"]
    assert cell["chosen"] == 1.0 and cell["base_chosen"] == 0.0
    read = resolver.expectations({"k20": found}, 20)
    assert read["A1"]["dev"]["reading"] == "supported" and read["A2"]["dev"]["value"] == 1.0


def test_stage_end_to_end(workdir: Path) -> None:  # noqa: F811 (fixture)
    """The resolve stage on test_pairtest's toy corpus: dev only, every k, no text committed."""
    extra = [
        clause(
            "24.301", "15.8.0", f"8.{n}", " ".join(f"word{n}x{i} token{i * n}" for i in range(30))
        )
        for n in range(1, 4)
    ]
    with (workdir / "data/nas_specs/corpus.jsonl").open("a") as handle:
        handle.writelines(json.dumps(c) + "\n" for c in extra)
    cli.main(["pairs-build", "e2_pair_test"])
    config = {
        **CONFIG,
        "chunk": {"size": 40, "overlap": 8},
        "runs": {
            "bm25_nostem__addressed_chunked": {
                "retriever": "bm25_nostem",
                "units": "addressed_chunked",
                "chunker": "toy_dense",
            }
        },
    }
    census_cfg = {"perms": 16, "bands": 8, "seed": 3}
    rc = {
        "retrieval": "bm25_nostem__addressed_chunked",
        "ks": [2, 5],
        "primary_k": 5,
        "near": 0.9,
        "window": 24,
        "control": 4,
        "failures": 3,
        "splits": ["dev", "held_out"],
    }
    (workdir / "params.yaml").write_text(
        yaml.safe_dump({"pairs": config, "census": census_cfg, "resolver": rc, "runs": {}})
    )
    cli.main(["resolve", "e3_resolver"])
    out = workdir / "results/e3_resolver"
    metrics = json.loads((out / "metrics.json").read_text())
    assert set(metrics["results"]) == {"k2", "k5"}
    assert any(k.startswith("control/") for k in metrics["queries"])
    assert any(k.startswith("e2/") for k in metrics["queries"])
    sample = [json.loads(line) for line in (out / "failures_sample.jsonl").open()]
    assert sample and all("text" not in row for row in sample)
    assert resolver.headline(metrics).startswith("dev k=5") or "held_out k=5" in resolver.headline(
        metrics
    )
    rows = [json.loads(line) for line in (out / "decisions.jsonl").open()]
    assert {r["decision"] for r in rows} <= {"single", "ambiguous", "none"}
