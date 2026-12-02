# Experiments

This document explains how to run, configure, track, resume, and evaluate experiments.

---

## Running a Baseline

<!-- Replace train.py and config names with your actual entry point and config names -->

```bash
python train.py --config-name baseline
```

This loads `configs/experiment/baseline.yaml` and logs to W&B under the project name defined in that config.

**Minimal working example with explicit overrides:**

```bash
python train.py \
  --config-name baseline \
  seed=42 \
  model.lr=1e-4 \
  data.batch_size=64 \
  trainer.max_epochs=50
```

---

## Configuration

Configs live in `configs/`. See [ARCHITECTURE.md](ARCHITECTURE.md) for the full layout.

**Creating a new experiment config:**

1. Copy an existing config: `cp configs/experiment/baseline.yaml configs/experiment/my_exp.yaml`
2. Edit the fields you want to change.
3. Run it: `python train.py --config-name my_exp`

**Hydra CLI overrides** (no file needed for one-off changes):

```bash
# Single key override
python train.py model.hidden_dim=256

# Swap a config group
python train.py model=large_transformer

# Append a new key not in any config file
python train.py +trainer.gradient_clip_val=1.0
```

**Multirun grid sweep:**

```bash
python train.py --multirun \
  model.lr=1e-3,1e-4,1e-5 \
  seed=0,1,2
```

This launches 9 jobs sequentially. Outputs land in `multirun/<timestamp>/`.

---

## Experiment Tracking (Weights & Biases)

### Setup

```bash
wandb login        # paste your API key from wandb.ai/authorize
```

### Initialising a run in code

```python
import wandb

wandb.init(
    project="<your-project-name>",   # Replace with your W&B project
    entity="<your-team>",            # Replace with your W&B username or team
    config=dict(cfg),                # Pass the full Hydra config
    name=cfg.experiment.name,        # Human-readable run name
)
```

### What gets logged

<!-- Update this list to match what your training loop actually logs -->

| Metric | Logged at | W&B key |
|---|---|---|
| Training loss | Every step | `train/loss` |
| Validation loss | Every epoch | `val/loss` |
| Primary metric | Every epoch | `val/<metric>` |
| Learning rate | Every step | `train/lr` |
| GPU memory | Every epoch | `system/gpu_mem_gb` |
| Checkpoint path | On save | `checkpoint_path` |

### Viewing runs

Go to [wandb.ai](https://wandb.ai) → your project → **Runs** table.
Group by `seed` or `model.lr` to compare sweeps.

---

## Resuming a Run

If a job is interrupted, resume from the latest checkpoint:

```bash
python train.py \
  --config-name my_exp \
  trainer.resume_from_checkpoint=outputs/<run_id>/checkpoints/last.ckpt
```

<!-- If you use W&B artifacts for checkpoints, show the artifact path instead -->

---

## Evaluating Results

```bash
python eval.py \
  --config-name my_exp \
  eval.checkpoint=outputs/<run_id>/checkpoints/best.ckpt
```

Output is written to `outputs/<run_id>/results.json`:

```json
{
  "accuracy": 0.847,
  "f1": 0.831,
  "checkpoint": "outputs/<run_id>/checkpoints/best.ckpt",
  "commit": "a3f9c12"
}
```

<!-- Replace metric names with those relevant to your task -->

---

## Compute Guidelines

<!-- Fill in realistic runtimes once you have them. These are placeholder tiers. -->

| Experiment size | Approx. GPU-hours | GPU tier | Notes |
|---|---|---|---|
| Smoke test (1 epoch) | < 0.1 h | Any GPU | Sanity check only |
| Quick ablation | 1–4 h | 1× A100 40 GB | Good for hyperparameter search |
| Full baseline run | 8–24 h | 1× A100 80 GB | Single seed |
| Full results (3 seeds) | 24–72 h | 2–4× A100 | Paper-quality numbers |

Record actual runtimes in your runs log (see [REPRODUCIBILITY.md](REPRODUCIBILITY.md)).
