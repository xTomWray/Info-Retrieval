# Reproducibility

This document defines what must be recorded to make results reproducible, and provides a checklist to complete before claiming a result in a paper or report.

---

## Why This Matters

Machine learning results are notoriously hard to reproduce. Small differences in random seeds, library versions, or data ordering can shift reported metrics by several percentage points. The ML community has documented this extensively — a 2019 NeurIPS study found that most published results could not be reproduced from the paper alone. This guide establishes a minimum standard so that any result logged in this repository can be reconstructed by a labmate or reviewer starting from scratch.

---

## Mandatory Record-Keeping

Every result worth reporting must have all of the following on record.

| Item | Where to record | Example |
|---|---|---|
| Random seed(s) | Config file + runs log | `seed: 42` |
| Git commit SHA | Runs log + W&B run tags | `a3f9c12` |
| Data version / hash | Runs log | `sha256: d4e5f6...` (see below) |
| Full config snapshot | Saved by Hydra to `outputs/<run>/.hydra/` | `config.yaml` |
| Environment snapshot | `requirements.txt` committed alongside the run tag | `pip freeze > requirements.txt` |
| Hardware spec | W&B system metrics or runs log | `A100 80 GB, CUDA 12.1` |

**Generating a data hash:**

```bash
# Single file
sha256sum data/processed/train.csv

# Directory (deterministic)
find data/processed/ -type f | sort | xargs sha256sum | sha256sum
```

**Snapshotting the environment:**

```bash
pip freeze > requirements-<run_id>.txt
# or, for conda:
conda env export > environment-<run_id>.yml
```

---

## Before You Claim a Result

Complete this checklist before adding a number to a draft, slide deck, or issue:

- [ ] Run at least **3 independent seeds**; report mean ± std
- [ ] Commit SHA recorded and pushed to remote
- [ ] Data hash matches the version used for all comparison runs
- [ ] Full Hydra config snapshot saved (check `outputs/<run>/.hydra/config.yaml`)
- [ ] Environment file (`pip freeze`) committed or attached to the W&B run
- [ ] Hardware spec noted (GPU model, VRAM, CUDA version)
- [ ] Checkpoint saved and accessible (not just on a local machine)
- [ ] Eval script run on the **held-out test set**, not the validation set
- [ ] No hyperparameters were tuned on the test set
- [ ] Results logged in the runs log below (or equivalent tracking system)

---

## Archiving a Run for a Paper

Follow these steps when a result is ready to include in a submission:

1. **Tag the commit:**
   ```bash
   git tag -a v1.0-<experiment-name> -m "Results for Table 1, baseline"
   git push origin v1.0-<experiment-name>
   ```

2. **Snapshot the environment:**
   ```bash
   pip freeze > requirements-v1.0-<experiment-name>.txt
   git add requirements-v1.0-<experiment-name>.txt
   git commit -m "chore: freeze env for v1.0-<experiment-name>"
   ```

3. **Upload checkpoint + config to persistent storage:**
   - Upload `outputs/<run>/checkpoints/best.ckpt` and `outputs/<run>/.hydra/config.yaml` to your lab's shared storage (e.g. shared drive, W&B artifacts, or institutional HPC).
   - Record the storage path in the runs log.

4. **Record in the runs log** (see template below).

5. **Verify reproducibility** before submission: ask a labmate to reproduce from the tag + config + checkpoint on a clean environment.

---

## Runs Log Template

Add a row here for every result worth keeping. Keep this table in version control.

<!-- Copy a row and fill it in for each experiment -->

| Date | Commit | Config | Primary metric | Seeds | Storage path | Notes |
|---|---|---|---|---|---|---|
| 2024-01-15 | `a3f9c12` | `experiment/baseline` | acc=84.7 ± 0.3 | 42, 0, 7 | `lab-nas/runs/v1.0-baseline/` | Matches Table 1 |
| <!-- date --> | <!-- SHA --> | <!-- config name --> | <!-- metric --> | <!-- seeds --> | <!-- path --> | <!-- notes --> |
