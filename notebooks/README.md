# Notebooks

## Getting started

Copy the template for every new experiment or analysis:

```bash
cp template.ipynb YYYY-MM-DD_short-description.ipynb
```

## Naming convention

`YYYY-MM-DD_short-description.ipynb` — e.g. `2026-03-19_baseline-eval.ipynb`

## Output stripping

Notebook outputs are stripped automatically before each commit via the
[nbstripout](https://github.com/kynan/nbstripout) pre-commit hook. To strip
outputs manually:

```bash
make nb-clean
```

## Running locally

```bash
make nb   # opens JupyterLab pointed at this directory
```

## Running in Google Colab

Upload the notebook directly via **File → Upload notebook**, or open it from
GitHub. No Colab-specific cells are needed — the template is portable as-is.
