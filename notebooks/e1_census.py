"""E1 collision census, read-only view of the committed results (no number is computed here)."""

import marimo

app = marimo.App()


@app.cell
def _():
    import json
    from pathlib import Path

    import marimo as mo

    folder = Path(__file__).parents[1] / "results" / "e1_collision_census"
    metrics = json.loads((folder / "metrics.json").read_text())
    pairs = [json.loads(line) for line in (folder / "pairs_sample.jsonl").read_text().splitlines()]
    return metrics, mo, pairs


@app.cell
def _(mo):
    def bars(title, values):
        """Horizontal bars of committed values in [0, 1] or counts (scaled to the largest)."""
        top = max(values.values(), default=1) or 1
        rows = "".join(
            f"<tr><td>{name}</td><td><div style='background:#4a78b5;height:12px;"
            f"width:{300 * value / top:.0f}px'></div></td><td>{value}</td></tr>"
            for name, value in values.items()
        )
        return mo.Html(f"<h4>{title}</h4><table>{rows}</table>")

    return (bars,)


@app.cell
def _(metrics, mo):
    mo.md(
        f"**Verdict under the registered kill rule:** {metrics['verdict']}  \n"
        f"H (masked, clauses, overall): {metrics['masked']['clause']['H']['overall']}"
    )


@app.cell
def _(bars, metrics, mo):
    mo.hstack(
        [
            bars(f"H by axis, {mode}", metrics[mode]["clause"]["H"])
            for mode in ("masked", "unmasked")
        ]
    )


@app.cell
def _(bars, metrics, mo):
    mo.hstack(
        [
            bars(
                "Confusable (exact twin) by axis, masked", metrics["masked"]["clause"]["confusable"]
            ),
            bars(
                "Diff classes in harmful pairs",
                metrics["masked"]["clause"]["diff_mix"]["pairs_with_class"],
            ),
        ]
    )


@app.cell
def _(bars, metrics):
    bars(
        "Groups by size (copies of a passage, sim >= 0.90, masked)",
        metrics["masked"]["clause"]["group_sizes"],
    )


@app.cell
def _(metrics, mo):
    robust = metrics["robustness"]["masked"]["clause"]
    table = [{"classifier": name, **values} for name, values in robust["H"].items()]
    mo.vstack(
        [
            mo.md(f"**Robustness reading (registered):** {metrics['robustness_reading']}"),
            mo.ui.table(table, label="H by classifier, masked clauses (overall and per axis)"),
        ]
    )


@app.cell
def _(bars, metrics):
    bars(
        "How many of the registered harmful clause pairs each stricter classifier keeps",
        metrics["robustness"]["masked"]["clause"]["survival_of_registered_pairs"],
    )


@app.cell
def _(mo, pairs):
    mo.ui.table(pairs, page_size=10, label="Sample of harmful and confusable pairs")


if __name__ == "__main__":
    app.run()
