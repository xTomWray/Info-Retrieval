# Agent guide

Read `docs/ARCHITECTURE.md` first. It lists every component and where new work goes.

## Commands

| Need | Command |
|---|---|
| State of every experiment, in a few lines | `ir status` |
| Run everything that is out of date | `dvc repro` |
| Run one experiment | `dvc repro evaluate@<id>` |
| Try a parameter without editing files | `dvc exp run -S runs.<id>.bm25.k1=0.9 evaluate@<id>` |
| Run a GPU queue on the owner's PC | commit `gpu/queue/<name>.yaml`, then `git push origin HEAD:gpu-run/<name>/<id>`; results come back on that branch and a pull request to main (`docs/GPU_RUNNER.md`) |
| Checks before committing | `make check && make test` |
| Accept a changed or new download | `ir fetch <source>`, review, `ir lock-hashes <source>`, commit `sources.lock.json` |

## Working cheaply

- Start with `ir status`. Do not open files under `results/` or `data/` to learn the state.
- Read `results/<id>/metrics.json` for numbers. Never print `run.trec`, `per_query.jsonl`,
  `corpus.jsonl` or `dvc.lock`; query them with `head`, `grep`, `wc` or `jq`.
- Long runs: `dvc repro > logs/repro.log 2>&1`, then read the last lines of the log.
- A new experiment is normally an edit to `params.yaml` plus one file in `experiments/`.

## Rules

- Do not add scripts, helper modules or abstractions that `docs/ARCHITECTURE.md` does not call for.
  If one is needed, add it to that file in the same change.
- Do not edit `dvc.lock` or anything under `results/` by hand; they are written by `dvc repro`.
- Commit code first, run `dvc repro`, then commit `dvc.lock` and `results/` together.
- Report a number only from `results/<id>/metrics.json` at a committed state.
