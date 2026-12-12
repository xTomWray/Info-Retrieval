"""E3 collision-aware resolver, read-only view of results/e3_resolver/metrics.json (the
expectations were read by the resolve stage; nothing is computed here)."""

import marimo

app = marimo.App()


@app.cell
def _():
    import json
    from pathlib import Path

    import marimo as mo

    path = Path(__file__).parents[1] / "results" / "e3_resolver" / "metrics.json"
    metrics = json.loads(path.read_text()) if path.exists() else {}
    return metrics, mo


@app.cell
def _(metrics, mo):
    rows = []
    for k, at in metrics.get("results", {}).items():
        for part, by_type in at.get("e2", {}).items():
            for qtype, cell in by_type.items():
                for cond in ("overall", "gold_in_top", "both_in_top"):
                    if cond in cell:
                        c = cell[cond]
                        keep = ("n", "chosen", "wrong", "unresolved", "base_chosen", "flagged_both")
                        rows.append(
                            {"k": k, "split": part, "type": qtype, "condition": cond}
                            | {key: c.get(key) for key in keep}
                        )
    mo.ui.table(rows, label="E2 queries: resolver against the retriever's top-1")


@app.cell
def _(metrics, mo):
    mo.ui.table(
        [
            {"k": k, "split": part, "construction": name}
            | {key: c.get(key) for key in ("n", "false_ambiguity", "harm", "lost", "chosen")}
            for k, at in metrics.get("results", {}).items()
            for part, by_type in at.get("control", {}).items()
            for name, c in by_type.items()
        ],
        label="Control queries (no near-identical partner)",
    )


@app.cell
def _(metrics, mo):
    mo.ui.table(
        [
            {"expectation": name, "split": part} | v
            for name, by in metrics.get("expectations", {}).items()
            for part, v in by.items()
        ],
        label="A1-A4 at the primary k",
    )


@app.cell
def _(mo):
    import json as _json
    from pathlib import Path as _Path

    b = _Path(__file__).parents[1] / "results" / "e3b_resolver" / "metrics.json"
    found = _json.loads(b.read_text()) if b.exists() else {}
    mo.ui.table(
        [
            {"expectation": name, "split": part} | v
            for name, by in found.get("expectations", {}).items()
            for part, v in by.items()
        ],
        label="E3b: B1-B4 at the primary k (results/e3b_resolver/metrics.json)",
    )


if __name__ == "__main__":
    app.run()
