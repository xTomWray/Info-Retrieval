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
    d = resolver.resolve_e3("TS 24.501 version 17.6.0 the UE shall start", [A, B, OTHER])
    assert d["decision"] == "single" and d["addresses"] == [B["id"]] and d["rule"] == "address"
    d = resolver.resolve_e3("Release 16 the UE shall start", [B, A])
    assert d["addresses"] == [A["id"]]


def test_diff_tokens_pick_the_member() -> None:
    d = resolver.resolve_e3("the UE shall not start the registration procedure", [B, A])
    assert d["decision"] == "single" and d["addresses"] == [A["id"]] and d["rule"] == "diff"
    # the side without "not" wins on the bigram across the gap; B and C are identical
    d = resolver.resolve_e3("the UE shall start the registration procedure", [A, B, C])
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
    d = resolver.resolve_e3("the network shall release the connection", [A, B, C])
    assert d["decision"] == "ambiguous" and set(d["addresses"]) == {A["id"], B["id"], C["id"]}
    assert d["diff"]["class"] == "MODAL" and d["diff"]["address_fields"] == ["release", "version"]
    d = resolver.resolve_e3("the network shall release the connection", [B, C])
    assert d["diff"]["class"] == "identical_text"
    # A's "not" beats B and C, which are identical to each other: both survive the other query
    d = resolver.resolve_e3("TS 24.501 the UE shall start the registration procedure", [B, A, C])
    assert d["decision"] == "ambiguous"


def test_unique_none_and_quoted_mentions() -> None:
    assert resolver.resolve_e3("bearer contexts", [OTHER, A])["rule"] == "unique"
    assert resolver.resolve_e3("anything", [])["decision"] == "none"
    quoting = unit("24.501@17.6.0#5.5.2", BODY.format(m="", n="10") + " see clause 5.5.1")
    other = unit("24.501@16.9.0#5.5.2", BODY.format(m="", n="10") + " see clause 5.5.1")
    d = resolver.resolve_e3("clause 5.5.1 the network shall release", [quoting, other])
    assert d["decision"] == "ambiguous" and d["quoted"] >= 1


def test_control_queries_and_outcomes() -> None:
    units = [A, B, OTHER]
    made = resolver.control_queries(units, {0, 1}, 10, 12, 5)
    assert [q["type"] for q in made] == ["content", "ambiguous", "address_version"]
    assert made[0]["qid"] == 5 and made[2]["text"].startswith("TS 24.301 version 17.1.0 ")
    d = resolver.resolve_e3(made[0]["text"], [OTHER])
    row = resolver.outcome(made[0], d, [2], units)
    assert row["chosen"] and not row["harm"] and not row["false_ambiguity"]
    q = {"qid": 0, "pair": "p", "set": "e2", "type": "ambiguous", "a": 0, "b": 1, "gold": None}
    row = resolver.outcome(q, resolver.resolve_e3("the network shall", [A, B]), [0, 1], units)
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
        resolver.outcome(qs[0], resolver.resolve_e3("shall not start", [B, A]), [1, 0], units),
        resolver.outcome(qs[1], resolver.resolve_e3("version 17.6.0 shall", [A, B]), [0, 1], units),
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


# ── E3b ─────────────────────────────────────────────────────────────────────────────────────

X = unit("24.501@17.6.0#6.2", "Bearer contexts are released when the session ends " * 4)
Y = unit("24.301@16.1.0#8.1", "Paging is sent by the network to reach an idle device " * 4)


def test_b_phrase_looks_past_an_unrelated_top1() -> None:
    d = resolver.resolve("the UE shall not start the registration procedure", [X, B, A, C])
    assert d["decision"] == "single" and d["chosen"] == [A["id"]]
    assert d["constraints"]["phrases"] and d["classes"] == [
        {"class": resolver.content_class(A)[:12], "addresses": [A["id"]]}
    ]


def test_b_classes_collapse_copies_and_address_filters() -> None:
    d = resolver.resolve("the network shall release the connection", [B, A, C])
    assert d["decision"] == "ambiguous"
    assert [c["addresses"] for c in d["classes"]] == [[B["id"], C["id"]], [A["id"]]]
    assert d["diff"]["class"] == "MODAL"
    d = resolver.resolve("TS 24.501 clause 5.5.1 the network shall release", [X, B, A, C])
    assert d["constraints"]["applied"] == ["spec", "clause"] and d["decision"] == "ambiguous"
    d = resolver.resolve("TS 24.501 version 16.9.0 the network shall release", [X, B, A, C])
    assert d["decision"] == "single" and d["chosen"] == [A["id"]]
    assert d["constraints"]["applied"] == ["spec", "version"]


def test_b_distinct_clauses_are_never_ambiguous_and_quotes_are_ignored() -> None:
    assert resolver.resolve("bearer contexts", [X, Y])["chosen"] == [X["id"]]
    assert resolver.resolve("x", [])["decision"] == "none"
    quoting = unit("24.501@17.6.0#5.5.2", "the UE proceeds as in clause 6.2 of this text " * 3)
    d = resolver.resolve("proceeds as in clause 6.2 of this", [quoting, X])
    assert d["constraints"]["quoted"] == [["clause", "6.2"]] and d["chosen"] == [quoting["id"]]


def test_b_scoring() -> None:
    units = [A, B, C, X]
    where = {u["id"]: u for u in units}
    q = {"qid": 0, "pair": "p", "set": "e2", "type": "content", "a": 0, "b": 1, "gold": "b"}
    d = resolver.resolve("the UE shall start the registration procedure", [X, C, A, B])
    row = resolver.outcome_b(q, d, [3, 2, 0, 1], units, where)
    assert row["content_correct"] and not row["address_correct"] and row["class_in_top"]
    assert row["base_address_correct"] is False
    amb = {**q, "type": "ambiguous", "gold": None}
    d = resolver.resolve("the network shall release the connection", [B, A])
    row = resolver.outcome_b(amb, d, [1, 0], units, where)
    assert row["contains_both"] and row["both_classes_in_top"]
    ctl = {**q, "set": "control", "a": 3, "b": 3, "gold": "a", "type": "content"}
    row = resolver.outcome_b(ctl, resolver.resolve("bearer contexts", [X, A]), [3, 0], units, where)
    assert row["content_correct"] and not row["harm"] and not row["false_ambiguity"]


def test_b_stage_end_to_end(workdir: Path) -> None:  # noqa: F811 (fixture)
    test_stage_end_to_end(workdir)
    params = yaml.safe_load((workdir / "params.yaml").read_text())
    params["resolver_b"] = params["resolver"]
    (workdir / "params.yaml").write_text(yaml.safe_dump(params))
    cli.main(["resolve-b", "e3b_resolver"])
    metrics = json.loads((workdir / "results/e3b_resolver/metrics.json").read_text())
    assert set(metrics["results"]) == {"k2", "k5"} and "B1" in metrics["expectations"]
    sample = [
        json.loads(x) for x in (workdir / "results/e3b_resolver/failures_sample.jsonl").open()
    ]
    assert all("text" not in row for row in sample)
    assert resolver.headline_b(metrics)


def test_b_phrases_of_another_family_do_not_move_a_right_top1() -> None:
    g = unit(
        "24.301@15.8.0#4.4", "Before paging ends the UE shall not start any new bearer at all " * 3
    )
    d = resolver.resolve("paging ends the UE shall not start any new bearer", [g, B, A])
    assert d["decision"] == "single" and d["chosen"] == [g["id"]]
