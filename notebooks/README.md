# Notebooks

Analysis notebooks are [marimo](https://marimo.io) notebooks, stored as Python files.

- They read from `results/`. Numbers that are reported come from the pipeline, not from a notebook.
- Create or edit one with `make nb`. Run one as a script with `python notebooks/<name>.py`.

## Notebooks

| Notebook | Shows | Open with |
|---|---|---|
| `e1_census.py` | E1 collision census: H by axis, confusable twins, diff classes, group sizes, the robustness table and the classifier overlap, the pair sample (all read from `results/e1_collision_census/`) | `uv run marimo run notebooks/e1_census.py` |
| `e2_pairs.py` | E2 pair test: pair counts, accuracy per configuration and query type (dev and held-out, with CIs), per stratum, and the readings of H1-H3 (all read from `results/e2_pair_test/`) | `uv run marimo run notebooks/e2_pairs.py` |
