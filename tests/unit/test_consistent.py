"""E3c consistent sets and scoring, on hand-made units (no specification text)."""

import json
from pathlib import Path

import yaml
from tests.unit.test_pairtest import words, workdir  # noqa: F401 (fixtures)
from tests.unit.test_resolver import A, B, C, X
from tests.unit.test_resolver import test_stage_end_to_end as resolver_stage

from info_retrieval import cli, consistent, resolver

UNITS = [A, B, C, X]


def q(kind: str, text: str, gold: str | None = "a", **extra: str) -> dict:
    return {
        "qid": 0,
        "pair": "p",
        "set": "e2",
        "type": kind,
        "a": 0,
        "b": 1,
        "gold": gold,
        "text": text,
        **extra,
    }


def test_consistent_sets_follow_window_and_cue() -> None:
    index = consistent.Index(UNITS)
    content = q("content", "the UE shall start the registration procedure")
    assert consistent.consistent(content, UNITS, index) == {1, 2}  # B and C, not A ("not")
    shared = q("ambiguous", "the network shall release the connection", gold=None)
    assert consistent.consistent(shared, UNITS, index) == {0, 1, 2}
    assert consistent.contiguous(shared, UNITS, index)
    version = q("address_version", "TS 24.501 version 17.6.0 the network shall release", gold="b")
    assert consistent.consistent(version, UNITS, index) == {1}
    release = q("address_release", "Release 17 the network shall release", gold="b")
    assert consistent.consistent(release, UNITS, index) == {1}
    gap = q("ambiguous", "the UE shall start the registration", gold=None)
    assert not consistent.contiguous(gap, UNITS, index)  # reads like the side without "not"


def test_scoring_against_classes() -> None:
    index = consistent.Index(UNITS)
    keys = [resolver.content_class(u) for u in UNITS]
    where = {u["id"]: i for i, u in enumerate(UNITS)}
    query = q("content", "the UE shall start the registration procedure")
    members = consistent.consistent(query, UNITS, index)
    d = resolver.resolve(query["text"], [X, C, A, B])
    row = consistent.score(query, d, [3, 2, 0, 1], where, members, keys)
    assert row["exact"] and row["recall"] == 1.0 and not row["base_exact"] and row["ceiling"]
    shared = q("ambiguous", "the network shall release the connection", gold=None)
    members = consistent.consistent(shared, UNITS, index)
    d = resolver.resolve(shared["text"], [B, A, C])
    row = consistent.score(shared, d, [1, 0, 2], where, members, keys)
    assert row["exact"] and row["size"] == "2" and not row["over"]


def test_stage_end_to_end(workdir: Path) -> None:  # noqa: F811 (fixture)
    resolver_stage(workdir)
    params = yaml.safe_load((workdir / "params.yaml").read_text())
    params["resolver_c"] = {**params["resolver"], "variants": ["e3b"]}
    (workdir / "params.yaml").write_text(yaml.safe_dump(params))
    cli.main(["resolve-c", "e3c_resolver"])
    metrics = json.loads((workdir / "results/e3c_resolver/metrics.json").read_text())
    assert set(metrics["results"]["e3b"]) == {"k2", "k5"}
    assert consistent.headline(metrics)
    rows = [json.loads(x) for x in (workdir / "results/e3c_resolver/failures_sample.jsonl").open()]
    assert all("text" not in r for r in rows)
