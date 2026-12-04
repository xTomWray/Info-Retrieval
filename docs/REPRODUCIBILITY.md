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

The runner is fresh but its DVC cache is not: the workflow restores `.dvc/cache` from earlier
runs (GitHub Actions cache, keyed on `dvc.lock`) and runs `dvc checkout` before `dvc repro`.
A stage whose dependencies and parameters still match `dvc.lock` and whose outputs are in that
cache is therefore not rerun; its outputs are checked out by hash. In particular the `fetch`
stages do not download again unless their parameters or code change. Only stages that DVC
reports as changed are recomputed on the runner. To recompute everything, delete the
`dvc-cache-*` entries under the repository's Actions caches before the run.

## Before reporting a number

- [ ] The commit is pushed and `metadata.yaml` shows no uncommitted code changes
- [ ] `dvc status` is clean at that commit
- [ ] The dataset revision in `params.yaml` is a commit hash, not `main`
- [ ] `experiments/<id>.yaml` states the decision rule written before the run
- [ ] The number is copied from `results/<id>/metrics.json`

## Known gaps

- The Experiments workflow copies the DVC cache (every version of `data/`, `run.trec` and
  `per_query.jsonl`, stored by content hash) to the Hugging Face bucket
  `xTomWray/IR-RAG-researchdata` under `dvc-cache/`, but only when the `HF_TOKEN` repository
  secret is set. The bucket is not yet configured as a DVC remote, so `dvc pull` does not work.
- The cache contains 3GPP specification files and text parsed from them. 3GPP restricts
  reproduction, so the bucket must stay private; a public release needs a copy without them.
- Runs so far use one deterministic method; seeds and repeated runs are not handled yet.
