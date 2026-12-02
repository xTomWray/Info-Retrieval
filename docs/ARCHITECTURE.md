# Architecture

This document describes how the repository is structured, what each module does, and how data flows through the system.

---

## Directory Tree

<!-- Replace annotations with your actual module purposes -->

```
<your-repo>/
├── configs/                  # Hydra config files (YAML)
│   ├── config.yaml           # Root config — defaults list lives here
│   ├── model/                # Model architecture configs
│   ├── data/                 # Dataset / dataloader configs
│   └── experiment/           # Named experiment configs (baselines, ablations)
│
├── data/                     # Local data store (not committed — see .gitignore)
│   ├── raw/                  # Immutable source data  (create locally; not tracked)
│   └── processed/            # Derived splits / features  (create locally; not tracked)
│
├── src/
│   ├── example.py            # Starter module — rename/replace when building your project
│   ├── example.ts            # TypeScript starter — rename/replace (or delete if unused)
│   ├── example.cpp           # C++ starter — rename/replace (or delete if unused)
│   └── <your_module>.py      # Your actual modules go here alongside example.py
│
├── scripts/                  # One-off shell / Python scripts (download, convert, etc.)
├── notebooks/                # Exploratory analysis (not production code)
├── tests/
│   ├── unit/                 # Fast, isolated tests — no GPU required
│   └── integration/          # End-to-end tests against real data / GPU
│
├── docs/                     # This directory
├── .github/                  # CI workflows and issue templates
├── pyproject.toml            # Package metadata + tool config (ruff, mypy, pytest)
├── Makefile                  # Thin wrapper: `make train`, `make test`, etc.
└── README.md
```

---

## Module Descriptions

<!-- Update the table to match your actual modules and entry points -->

| Module | Responsibility | Key entry points |
|---|---|---|
| `src/<project>/data/` | Load, split, and preprocess datasets | `Dataset.__getitem__`, `build_dataloader()` |
| `src/<project>/models/` | Define model architectures | `build_model(cfg)` |
| `src/<project>/training/` | Training loop, loss, optimisation | `Trainer.fit()`, `train.py` |
| `src/<project>/evaluation/` | Compute and report metrics | `evaluate()`, `eval.py` |
| `src/<project>/utils/` | Cross-cutting concerns | `seed_everything()`, `load_checkpoint()` |

---

## Configuration System

This project uses **[Hydra](https://hydra.cc/)** for configuration management.

**Root config (`configs/config.yaml`):**

```yaml
defaults:
  - model: baseline      # loads configs/model/baseline.yaml
  - data: cifar10        # loads configs/data/cifar10.yaml
  - experiment: default  # loads configs/experiment/default.yaml
  - _self_

seed: 42
output_dir: outputs/
```

**Overriding values at the command line:**

```bash
# Change a single key
python train.py model.hidden_dim=512

# Swap an entire config group
python train.py model=transformer data=imagenet

# Multirun sweep over a grid
python train.py --multirun model.lr=1e-3,1e-4 model.dropout=0.1,0.3
```

**Adding a new config:**
Create `configs/<group>/<name>.yaml`, then reference it in the defaults list or override it on the CLI.

---

## Data Flow

```
data/raw/
   │
   ▼
[scripts/preprocess.py]
   │  tokenisation / normalisation / splits
   ▼
data/processed/
   │
   ▼
[src/<project>/data/]  ←── configs/data/*.yaml
   │  DataLoader, augmentation
   ▼
[src/<project>/models/]  ←── configs/model/*.yaml
   │  forward pass
   ▼
[src/<project>/training/]
   │  loss, backward, optimiser step
   ▼
outputs/<run_id>/
   ├── checkpoints/
   ├── metrics.json
   └── .hydra/config.yaml   ← full config snapshot (auto-saved by Hydra)
```

---

## Multi-Language Layout

If the project uses TypeScript or C++, the directory tree expands as follows:

```
<your-repo>/
├── ...                           # (existing Python layout above)
│
├── src/                          # TypeScript source lives alongside Python source
│   ├── <your-module>.ts          # Flat layout — mirrors the Python src/ convention
│   └── <your-module>.test.ts     # Co-located tests (vitest)
├── package.json                  # Node dependencies (activates TS Makefile targets)
├── tsconfig.json                 # TypeScript compiler config
│
├── include/                      # C++ public headers
│   └── <your-module>.hpp
├── src/
│   └── <your-module>.cpp         # C++ implementation files
├── tests/
│   └── test_<your-module>.cpp    # GoogleTest suites
└── CMakeLists.txt                # CMake root (activates C++ Makefile targets)
```

**Activating language-specific tooling:**
- TypeScript: add `package.json` → `make ts-install`, `make ts-test`, etc. become available
- C++: add `CMakeLists.txt` → `make cpp-build`, `make cpp-test`, etc. become available
- Pre-commit hooks: uncomment the relevant section in `.pre-commit-config.yaml`

---

## Key Files for Newcomers

Start here before touching anything else:

| File | Why it matters |
|---|---|
| `configs/config.yaml` | Understand defaults before running any experiment |
| `src/<project>/models/<your_model>.py` | Core model definition |
| `src/<project>/training/trainer.py` | Training loop logic |
| `src/<project>/data/dataset.py` | How raw data becomes batches |
| `train.py` | Top-level entry point — read the argument parsing |
| `pyproject.toml` | Dependency versions and tool configuration |
| `.github/workflows/ci.yml` | CI pipeline; comment/uncomment language blocks to toggle checks |
