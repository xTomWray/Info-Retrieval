# Setup Guide

This document covers everything needed to go from a fresh machine to a running experiment.

> **Note:** This project uses [Python / TypeScript / C++] — see the relevant Prerequisites section
> below. Remove sections that don't apply once you've confirmed the project stack.

---

## Prerequisites

<!-- Update versions and hardware requirements to match your project -->

### Python

| Requirement | Minimum | Recommended | Notes |
|---|---|---|---|
| Python | 3.12 | 3.12 | Use `mise` or `pyenv` to manage versions |
| CUDA | 11.8 | 12.1 | Check with `nvcc --version` |
| GPU VRAM | 8 GB | 24 GB | Required for full-batch training |
| RAM | 16 GB | 32 GB | Preprocessing is memory-intensive |
| Disk | 50 GB | 200 GB | Raw datasets + checkpoints |

### TypeScript

<!-- Remove this section if the project has no TypeScript component -->

| Requirement | Minimum | Recommended | Notes |
|---|---|---|---|
| Node.js | 20 LTS | 22 LTS | Use `mise install node 22` or nvm |
| npm | 10 | 10 | Included with Node |

### C++

<!-- Remove this section if the project has no C++ component -->

| Requirement | Minimum | Recommended | Notes |
|---|---|---|---|
| CMake | 3.20 | 3.28 | Check with `cmake --version` |
| Compiler | GCC 12 / Clang 15 | GCC 14 / Clang 18 | C++17 required, C++20 recommended |
| clang-format | 15 | 18 | For code formatting |

---

## Quickstart

### 1. Clone the repository

```bash
git clone https://github.com/<your-org>/<your-repo>.git
cd <your-repo>
```

### 2. Create and activate a virtual environment

**Option A — conda (recommended for CUDA management):**

```bash
conda create -n <env-name> python=3.12
conda activate <env-name>
# Install CUDA-aware PyTorch (update URL for your CUDA version)
conda install pytorch torchvision torchaudio pytorch-cuda=12.1 -c pytorch -c nvidia
```

**Option B — pip + venv:**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
```

### 3. Install project dependencies

```bash
pip install -e ".[dev]"
```

<!-- If you use a plain requirements.txt instead of pyproject.toml, replace the above with: -->
<!-- pip install -r requirements.txt -->

### 4. Smoke test

```bash
make test
```

Expected output:

```
..........  10 passed in 2.34s
```

Or, for a quick CUDA check if using PyTorch:

```bash
python -c "import torch; print('CUDA available:', torch.cuda.is_available())"
```

---

## Environment Verification

Run these checks before your first experiment:

```bash
# Python version
python --version          # should print Python 3.12.x

# CUDA / GPU
python -c "import torch; print(torch.version.cuda)"
python -c "import torch; print(torch.cuda.get_device_name(0))"

# Key packages
python -c "import wandb; print('wandb', wandb.__version__)"
python -c "import hydra; print('hydra', hydra.__version__)"

# Project imports resolve
python -c "from example import Point; print('OK')"
# Replace with an actual import from your project once you rename example.py
```

---

## Development Install

For contributors making code changes:

```bash
# Editable install (changes to src/ take effect immediately)
pip install -e ".[dev]"

# Install pre-commit hooks (runs ruff + mypy before every commit)
pre-commit install

# Verify hooks work
pre-commit run --all-files
```

---

## TypeScript Quickstart

<!-- Remove this section if the project has no TypeScript component -->

```bash
# Install Node dependencies
make ts-install

# Lint, format, and type-check
make ts-lint
make ts-type-check

# Run tests
make ts-test
```

---

## C++ Quickstart

<!-- Remove this section if the project has no C++ component -->

```bash
# Configure and build
make cpp-build

# Run tests via CTest
make cpp-test
```

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `CUDA available: False` | PyTorch CPU-only build | Reinstall with the conda CUDA channel (step 2A) |
| `ModuleNotFoundError: No module named 'src'` | Package not installed | Run `pip install -e .` from repo root |
| `FileNotFoundError: data/raw/...` | Data not downloaded | Follow [DATASETS.md](DATASETS.md) |
| `wandb: error: not logged in` | W&B not authenticated | Run `wandb login` and paste your API key |
| `hydra.errors.HydraException` | Config key mismatch | Check `configs/` and compare to error message |
| Pre-commit hook fails on push | Linting or type errors | Run `ruff check . --fix && mypy src/` then re-stage |
| `npm: command not found` | Node.js not installed | Install via `mise install node 22` |
| TypeScript `ts-install` fails with peer deps | Incompatible package versions | Run `npm install --legacy-peer-deps` |
| CMake configure fails | Missing compiler or CMake too old | Check `cmake --version`; update if < 3.20 |
| `mypy` fails with "Module X has no attribute Y" | Missing type stubs | Run `pip install types-X` or add `X` to `[[tool.mypy.overrides]]` with `ignore_missing_imports = true` in `pyproject.toml` |
| `mypy` strict errors in third-party library code | Library has no stubs | Add `[[tool.mypy.overrides]]` block in `pyproject.toml`: `module = "library_name.*"`, `ignore_missing_imports = true` |
| `mypy` reports errors in `tests/` | Test helpers untyped | Add `[[tool.mypy.overrides]]` for `tests.*` with `disallow_untyped_defs = false` |
| Pre-commit mypy hook fails but `mypy` passes locally | Hook missing `additional_dependencies` | Add the package's stub package to `additional_dependencies` in `.pre-commit-config.yaml` under the mypy hook |

<!-- Add project-specific failure modes here as you discover them -->
