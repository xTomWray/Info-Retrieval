"""E1 census: units, axes, token classes, masking, harmful versus confusable."""

import json
from pathlib import Path

import pytest

from info_retrieval import census, cli

BASE = (
    "The UE shall start timer T3510 and send a REGISTRATION REQUEST message to the network "
    "as specified in clause 5.5.1.2.2 of this specification with the value of 15 seconds "
    "before entering the state 5GMM-REGISTERED-INITIATED for the procedure"
)


def clause(
    spec: str, version: str, number: str, text: str, title: str = "Registration"
) -> dict[str, str]:
    return {
        "_id": f"{spec}@{version}#{number}",
        "spec": spec,
        "version": version,
        "clause": number,
        "title": title,
        "text": text,
    }


def test_token_classes_and_masking() -> None:
    kinds = {
        t: k
        for t, k, _, _ in census.tokenize(
            "shall not T3510 #11 REGISTRATION 5_x 15 clause 5.1 9.9.3.13 [13] v18.9.0 the"
        )
    }
    assert kinds == {
        "shall": "MODAL",
        "not": "MODAL",
        "t3510": "IDENTIFIER",
        "#11": "IDENTIFIER",
        "registration": "IDENTIFIER",
        "5_x": "IDENTIFIER",
        "15": "NUMBER",
        "clause": "OTHER",
        "5.1": "REFERENCE",
        "9.9.3.13": "REFERENCE",
        "13": "REFERENCE",
        "v18.9.0": "REFERENCE",
        "the": "OTHER",
    }
    unit = {"tokens": census.tokenize("see clause 5.1 and 15")}
    assert census.sequence(unit, True) == ["see", "clause", "<ref>", "and", "15"]
    assert census.sequence(unit, False) == ["see", "clause", "5.1", "and", "15"]


def test_axes_classes_and_census_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [
        clause("24.501", "15.7.0", "5.1", BASE),
        # release, aligned: the timer value changes (NUMBER) -> harmful
        clause("24.501", "16.15.0", "5.1", BASE.replace("15 seconds", "30 seconds")),
        # release, aligned: only the reference changes -> exact under masking (confusable)
        clause("24.501", "17.18.1", "5.1", BASE.replace("5.5.1.2.2", "5.5.1.2.3")),
        # release, moved: the modal changes -> harmful
        clause("24.501", "17.18.1", "5.9", BASE.replace("shall start", "may start")),
        # spec, same release: the identifier changes -> harmful
        clause("24.301", "15.8.0", "5.1", BASE.replace("REGISTRATION REQUEST", "ATTACH REQUEST")),
        # scope, same document: an OTHER word changes -> near-identical but not harmful
        clause("24.501", "15.7.0", "6.1", BASE.replace("network", "core")),
        # spec, different release: not counted
        clause("24.301", "18.9.0", "7.1", BASE.replace("15 seconds", "45 seconds")),
        clause("24.501", "15.7.0", "foreword", BASE, "Foreword"),
        clause("24.501", "15.7.0", "8.1", "Void", "Void"),
        clause("24.501", "15.7.0", "8.2", "Too short to count."),
        clause("24.501", "15.7.0", "G", BASE, "Annex G (informative): Change history"),
    ]
    table = {
        "_id": "24.501@15.7.0#table:5.1.1",
        "spec": "24.501",
        "version": "15.7.0",
        "clause": "24.501@15.7.0#5.1",
        "label": "5.1.1",
        "cells": [{"row": 1, "col": 1, "text": BASE}],
    }
    copy = {**table, "_id": "24.501@16.15.0#table:5.1.1", "version": "16.15.0"}
    found, excluded = census.units(rows, [table, copy], 20)
    assert excluded["clause"] == {"unnumbered": 1, "void": 1, "short": 1, "change history": 1}
    by = {u["id"]: u for u in found}
    a = by["24.501@15.7.0#5.1"]
    assert census.axis(a, by["24.501@16.15.0#5.1"]) == "RELEASE_aligned"
    assert census.axis(a, by["24.501@17.18.1#5.9"]) == "RELEASE_moved"
    assert census.axis(a, by["24.301@15.8.0#5.1"]) == "SPEC"
    assert census.axis(a, by["24.501@15.7.0#6.1"]) == "SCOPE"
    assert census.axis(a, by["24.301@18.9.0#7.1"]) is None
    result = census.compare(a, by["24.501@16.15.0#5.1"], True)
    assert result["sim"] >= 0.9 and result["classes"] == {"NUMBER": 2} and census.harmful(result)
    assert census.compare(a, by["24.501@17.18.1#5.1"], True)["exact"]
    unmasked = census.compare(a, by["24.501@17.18.1#5.1"], False)
    assert unmasked["classes"] == {"REFERENCE": 2} and not census.harmful(unmasked)
    assert census.compare(a, by["24.501@17.18.1#5.9"], True)["classes"] == {"MODAL": 2}
    assert census.compare(a, by["24.301@15.8.0#5.1"], True)["classes"] == {"IDENTIFIER": 2}
    scope = census.compare(a, by["24.501@15.7.0#6.1"], True)
    assert scope["classes"] == {"OTHER": 2} and not census.harmful(scope)
    assert census.diff_tokens(a, by["24.501@15.7.0#6.1"], True) == {
        "OTHER": ["a:network", "b:core"]
    }
    assert "15 seconds" in census.context(a, 23)

    data = tmp_path / "data" / "nas"
    data.mkdir(parents=True)
    (data / "corpus.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (data / "tables.jsonl").write_text(json.dumps(table) + "\n" + json.dumps(copy) + "\n")
    config = {
        "source": "nas",
        "min_tokens": 20,
        "near": 0.9,
        "similar": 0.8,
        "perms": 16,
        "bands": 8,
        "seed": 1,
        "recall_sample": 500,
        "sensitivity": {"min_tokens": [10, 20, 40], "threshold": [0.85, 0.9, 0.95]},
        "sample": {"harmful": 30, "confusable": 10},
        "release_corpora": [["24.501@15.7.0", "24.301@15.8.0"]],
        "review": 100,
    }
    monkeypatch.chdir(tmp_path)
    (tmp_path / "params.yaml").write_text(json.dumps({"census": config, "runs": {}}))
    cli.main(["census", "e1"])
    out = tmp_path / "results" / "e1"
    metrics = json.loads((out / "metrics.json").read_text())
    h = metrics["masked"]["clause"]["H"]
    assert metrics["candidate_recall"]["recall"] == 1.0
    assert (h["RELEASE_aligned"], h["RELEASE_moved"], h["SPEC"], h["SCOPE"]) == (
        round(3 / 7, 4),  # 5.1 in 15.7.0, 16.15.0, 17.18.1: the timer value differs
        round(6 / 7, 4),  # 5.9 (modal) and 24.301 7.1 (value, message) against 5.1 copies
        round(3 / 7, 4),  # 24.301@15.8.0 5.1 (message name) against 24.501@15.7.0 5.1 and 6.1
        round(2 / 7, 4),  # 5.1 and 5.9 of 17.18.1 (modal); 5.1 and 6.1 of 15.7.0 are harmless
    )
    assert h["overall"] == 1.0 and metrics["verdict"] == "supports"
    assert metrics["masked"]["clause"]["confusable"]["RELEASE_aligned"] == round(2 / 7, 4)
    assert metrics["unmasked"]["clause"]["confusable"]["overall"] == 0.0
    assert metrics["masked"]["clause"]["diff_mix"]["pairs_with_class"]["NUMBER"] >= 1
    assert metrics["masked"]["table"]["confusable"]["RELEASE_aligned"] == 1.0
    minimal = [json.loads(x) for x in (out / "minimal_pairs.jsonl").read_text().splitlines()]
    assert {p["axis"] for p in minimal} == {"RELEASE_aligned", "RELEASE_moved", "SPEC", "SCOPE"}
    assert all("text" not in p and p["sim"] >= 0.9 for p in minimal)
    sample = [json.loads(x) for x in (out / "pairs_sample.jsonl").read_text().splitlines()]
    assert {p["type"] for p in sample} == {"harmful", "confusable"}
    assert all(len(p["context_a"]) <= 300 for p in sample)
    assert metrics["sensitivity"]["threshold"]["0.95"] <= h["overall"]
    robust = metrics["robustness"]["masked"]["clause"]
    assert robust["survival_of_registered_pairs"]["registered"] == len(
        [p for p in minimal if p["kind"] == "clause"]
    )
    assert robust["H"]["substitution"]["RELEASE_aligned"] == round(3 / 7, 4)  # 15 -> 30 seconds
    assert robust["H"]["strict"]["SPEC"] == 0.0  # REGISTRATION -> ATTACH is not a strict identifier
    assert robust["H_single_release"]["24.501@15.7.0 + 24.301@15.8.0"]["units"] == 3
    assert robust["moved_pairs"]["renumbered"] + robust["moved_pairs"]["sibling"] >= 1
    assert metrics["robustness_reading"] == "robustly supported"
    assert sum(p["minimal"] for p in minimal) >= 1
    import csv

    with (out / "review_sample.csv").open() as handle:
        sheet = list(csv.DictReader(handle))
    assert sheet and all(row["substantive (y/n)"] == "" and row["note"] == "" for row in sheet)
    assert all(len(row["context_a"]) <= 200 for row in sheet)


def test_stricter_classifiers_and_templates() -> None:
    def unit(text: str, number: str, version: str = "15.7.0") -> dict[str, object]:
        return {
            "tokens": census.tokenize(text),
            "kind": "clause",
            "spec": "24.501",
            "version": version,
            "number": number,
        }

    base = "the UE shall send the message to the network when timer T3510 expires after 15 seconds"
    value = census.compare(unit(base, "1"), unit(base.replace("15", "30"), "1", "16.15.0"), True)
    assert value["substitution"] and value["strict"] and value["numeric_modal"]
    negated = census.compare(
        unit(base, "1"), unit(base.replace("shall", "shall not"), "1", "16.15.0"), True
    )
    assert negated["substitution"]
    caps = census.compare(unit(base, "1"), unit(base.replace("UE", "MS"), "1", "16.15.0"), True)
    assert census.harmful(caps) and not caps["strict"] and not caps["substitution"]
    spaced = census.compare(
        unit("the containerIE is sent", "1"), unit("the container IE is sent", "2"), True
    )
    assert spaced["editorial"] and census.harmful(spaced)
    turned = census.compare(
        unit("direction UE to network for the message", "1"),
        unit("direction network to UE for the message", "2"),
        True,
    )
    assert turned["reorder"] and not turned["editorial"]
    found = [unit(base.replace("15", str(n)), f"8.{n}") for n in range(10)] + [unit(base, "9.1")]
    rows = census.scored(found, {(i, j) for i in range(11) for j in range(i + 1, 11)}, True, 0.8)
    robust = census.robustness(found, rows, "clause", 5, 0.9, [])
    assert robust["template_groups"] == 1 and robust["template_units_removed"] == 11
    assert robust["H"]["registered_no_templates"]["overall"] == 0.0
