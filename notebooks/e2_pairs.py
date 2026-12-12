"""E2 pair test, read-only view of the committed results (the expectations are read with
pairtest.hypotheses from the committed bootstrap replicates; nothing else is computed here)."""

import marimo

app = marimo.App()


@app.cell
def _():
    import json
    from pathlib import Path

    import marimo as mo

    from info_retrieval import pairtest

    folder = Path(__file__).parents[1] / "results" / "e2_pair_test"
    summary = json.loads((folder / "pairs.json").read_text())
    found = {
        p.parent.name: json.loads(p.read_text()) for p in sorted(folder.glob("*/metrics.json"))
    }
    for name, metrics in found.items():  # follow-up measures of runs made before them
        extra = folder / name / "followup.json"
        if "followup" not in metrics and extra.exists():
            metrics["followup"] = json.loads(extra.read_text())
    spans = (
        json.loads((folder / "spans.json").read_text()) if (folder / "spans.json").exists() else {}
    )
    return found, mo, pairtest, spans, summary


@app.cell
def _(mo, summary):
    mo.ui.table(
        [
            {
                "tier": tier,
                "before cap": t["pairs_before_cap"],
                "groups": t["groups"],
                "after cap": t["pairs_after_cap"],
                "with queries": t["pairs_with_queries"],
            }
            for tier, t in summary["tiers"].items()
        ],
        label="Pairs (results/e2_pair_test/pairs.json)",
    )


@app.cell
def _(found, mo):
    def row(name, metrics, split, width="W24"):
        cells = metrics["results"]["primary"][width]
        out = {"configuration": name, "split": split}
        for qtype in ("content", "address_primary", "address_release", "address_version"):
            overall = cells[qtype][split]["overall"]
            out[f"{qtype} pairwise"] = overall.get("pairwise")
            out[f"{qtype} paired"] = overall.get("paired")
            out[f"{qtype} CI"] = overall.get("pairwise_ci")
        out["ambiguous both@10"] = cells["ambiguous"][split]["overall"].get("both_top10")
        return out

    mo.ui.table(
        [row(n, m, s) for n, m in found.items() for s in ("dev", "held_out")],
        label="Primary tier, W 24",
    )


@app.cell
def _(found, mo):
    strata = [
        "RELEASE_aligned",
        "RELEASE_moved_sibling",
        "RELEASE_moved_renumbered",
        "SPEC",
        "SCOPE",
    ]
    mo.ui.table(
        [
            {"configuration": n, "query": q}
            | {
                s: m["results"]["primary"]["W24"][q]["held_out"]["by_stratum"][s].get("pairwise")
                for s in strata
            }
            for n, m in found.items()
            for q in ("content", "address_primary")
        ],
        label="Held-out pairwise accuracy by stratum (primary tier, W 24)",
    )


@app.cell
def _(found, mo, pairtest):
    readings = pairtest.hypotheses(found)
    mo.ui.table(
        [
            {"expectation": h, "retriever": r, "reading": v["reading"], "95% CI": v["ci"]}
            for h, by in readings.items()
            for r, v in sorted(by.items())
        ],
        label="Registered expectations (held-out, primary tier, W 24)",
    )


@app.cell
def _(mo, spans):
    mo.ui.table(
        [
            {"model": m, "units": v[u]["units"], "variant": u}
            | v[u]["length_tokens"]
            | {f"units > {k}": n for k, n in v[u]["units_truncated"].items()}
            | {f"primary pairs beyond {k}": n for k, n in v[u]["primary_pairs_beyond"].items()}
            for m, v in spans.items()
            for u in ("plain", "addressed")
        ],
        label="Unit lengths in each dense model's tokens (results/e2_pair_test/spans.json)",
    )


@app.cell
def _(found, mo):
    def followup_rows(qtype):
        out = []
        for name, metrics in found.items():
            if "followup" not in metrics:
                continue
            cell = metrics["followup"]["W24"][qtype]["held_out"]
            row = {"configuration": name, "query": qtype}
            for key in ("conditional_any", "conditional_both"):
                row[f"{key} pairwise"] = cell[key].get("pairwise")
                row[f"{key} CI"] = cell[key].get("pairwise_ci")
                row[f"{key} n"] = cell[key].get("n_queries")
            for model, split in cell["by_span"].items():
                short = model.split("/")[-1]
                for side in ("in", "beyond"):
                    row[f"{short} {side} pairwise"] = split[side].get("pairwise")
                    row[f"{short} {side} paired"] = split[side].get("paired")
                    row[f"{short} {side} n"] = split[side].get("n_pairs")
            out.append(row)
        return out

    mo.vstack(
        [
            mo.ui.table(
                followup_rows(q), label=f"Held-out, primary, W 24, {q}: conditional and in/beyond"
            )
            for q in ("content", "address_primary")
        ]
    )


if __name__ == "__main__":
    app.run()
