# Reproducibility

## What is recorded for every run

| Item | Where |
|---|---|
| Code version | git commit; also written to `results/<id>/metadata.yaml` with a flag for uncommitted code changes |
| Parameters | `params.yaml` (git); the values each stage read are copied into `dvc.lock` |
| Input and output hashes of every stage | `dvc.lock` (git) |
| Per-file hashes of the dataset | `results/<id>/manifest.json` (git) |
| Dataset origin and resolved commit | `data/<source>/source.json`, copied into `metadata.yaml` |
| Expected sha256 of every downloaded file | `sources.lock.json` (git); the fetch fails on any difference |
| Parser check against the GSMA/3GPP mirror | `results/sources/gsma_3gpp_parse_check.json` (git) |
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

`dvc repro` runs on the owner's PC through a queue (`gpu/queue/pipeline.yaml`, pushed as
`gpu-run/pipeline/<id>`; `docs/GPU_RUNNER.md`): the self-hosted runner checks out the pushed
commit, runs it and commits `dvc.lock` and `results/` to that branch as `github-actions[bot]`;
the owner merges the pull request. Each run's `provenance.json` names the runner and the
workflow run. The Experiments workflow does the same on a clean hosted runner, but only when
started by hand.

Neither run recomputes everything: the workflow runs `dvc pull` from the
bucket before `dvc repro`. A stage whose dependencies and parameters still match `dvc.lock` is
checked out from the bucket and skipped. To force a full recomputation, run `dvc repro --force`
locally or change the stage's inputs.

## Downloaded files

Every file a source downloads (3GPP archive zips, mirror files, Hugging Face files at a pinned
commit) must have the sha256 recorded for it in `sources.lock.json`, or `ir fetch` fails and
lists the expected and observed hashes. To accept a deliberate change (a new file, or an
upstream file that legitimately changed):

```bash
ir fetch <source>         # fails, listing the observed sha256 of each file
ir lock-hashes <source>   # records the files now under data/<source>/raw
git diff sources.lock.json   # review, then commit
```

A revision that is not a full commit hash must resolve through the hub, or the fetch fails.
`ir retrieve` refuses to run when the collection differs from `results/<id>/manifest.json`.

## Data store

Every DVC-tracked output (all versions of `data/`, `run.trec` and `per_query.jsonl`) is stored by
content hash in the private Hugging Face bucket `xTomWray/IR-RAG-researchdata` under `dvc-cache/`.
It is the default DVC remote. The runner uploads with `hf sync` after each run and then checks
with `dvc status --cloud` that nothing is missing.

To read it you need a Hugging Face token with access to the bucket:

```bash
dvc remote modify --local hf password "Bearer $HF_TOKEN"   # stored in .dvc/config.local, not in git
dvc pull
```

## Before reporting a number

- [ ] The commit is pushed and `metadata.yaml` shows no uncommitted code changes
- [ ] `dvc status` is clean at that commit
- [ ] The dataset revision in `params.yaml` is a commit hash, not `main`
- [ ] `experiments/<id>.yaml` states the decision rule written before the run
- [ ] The number is copied from `results/<id>/metrics.json`

## Known gaps

- The bucket contains 3GPP specification files and text parsed from them, including the
  Markdown of the GSMA/3GPP mirror (sources `gsma_3gpp` and `nas_specs`), which stays 3GPP property. 3GPP restricts
  reproduction, so the bucket must stay private. A public release (Zenodo, at publication)
  needs a copy without them; those files are reproducible from the pinned URLs and hashes.
- Uploads go through `hf sync`, not `dvc push`, so only the runner's workflow uploads today.
- Runs so far use one deterministic method; seeds and repeated runs are not handled yet.
