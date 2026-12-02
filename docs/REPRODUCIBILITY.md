# Reproducibility

## What is recorded for every run

| Item | Where |
|---|---|
| Code version | git commit; also written to `results/<id>/metadata.yaml` with a flag for uncommitted code changes |
| Parameters | `params.yaml` (git); the values each stage read are copied into `dvc.lock` |
| Input and output hashes of every stage | `dvc.lock` (git) |
| Per-file hashes of the dataset | `results/<id>/manifest.json` (git) |
| Dataset origin and resolved commit | `data/<source>/source.json`, copied into `metadata.yaml` |
| Environment | `uv.lock` (git); library versions actually loaded are in `metadata.yaml` |
| Ranked results | `results/<id>/run.trec` (DVC cache) |
| Scores | `results/<id>/metrics.json` (git) and `per_query.jsonl` (DVC cache) |

## Rerun a result

```bash
git checkout <commit>
make dev
dvc repro            # reruns only stages whose inputs changed
ir status
```

`dvc status` reports nothing when the working tree matches `dvc.lock`.

## Independent rerun

The Experiments workflow runs `dvc repro` on a clean GitHub runner for every pull request that
touches the pipeline, then commits `dvc.lock` and `results/` to the branch as `github-actions[bot]`.
A result committed that way was produced from the lockfile alone, not on a developer machine.

## Before reporting a number

- [ ] The commit is pushed and `metadata.yaml` shows no uncommitted code changes
- [ ] `dvc status` is clean at that commit
- [ ] The dataset revision in `params.yaml` is a commit hash, not `main`
- [ ] `experiments/<id>.yaml` states the decision rule written before the run
- [ ] The number is copied from `results/<id>/metrics.json`

## Known gaps

- No DVC remote is configured, so `run.trec`, `per_query.jsonl` and `data/` exist only in the
  local DVC cache and in GitHub Actions artifacts.
- Runs so far use one deterministic method; seeds and repeated runs are not handled yet.
