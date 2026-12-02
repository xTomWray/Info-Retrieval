# Onboarding Guide

<!-- MACC Lab | Stevens Institute of Technology -->

Welcome to the lab. This guide walks you through your first three weeks, from cloning the repo to
running your first experiment. Take it at your own pace — ask questions early.

---

## Week 1: Get Your Environment Running

### 1. Clone the repository

```bash
git clone https://github.com/<your-org>/<your-repo>.git
cd <your-repo>
```

### 2. Set up a Python environment

**Option A — venv (recommended for most students):**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
```

**Option B — conda (if you need CUDA managed alongside Python):**

```bash
conda create -n <env-name> python=3.12
conda activate <env-name>
```

### 3. Install dependencies and pre-commit hooks

```bash
make dev
```

This installs the package in editable mode plus all dev dependencies, then registers pre-commit
hooks that run ruff and mypy automatically before every commit.

### 4. Smoke test

```bash
make test
```

If you see green output (or "no tests ran") you're good. If you see failures, check
[Common First-Week Problems](#common-first-week-problems) below.

---

## Week 2: Make Your First Contribution

### Understand the CI pipeline

Every PR runs the checks defined in `.github/workflows/ci.yml`. The pipeline:

1. Runs `ruff check .` — linting
2. Runs `ruff format --check .` — formatting
3. Runs `mypy src/` — type checking
4. Runs `pytest tests/ -q --cov=src --cov-fail-under=80` — tests with coverage

You can run all of these locally with:

```bash
pre-commit run --all-files   # ruff + mypy
make test-all                # pytest
```

### Open your first PR

1. Create a branch: `git checkout -b feature/your-first-change`
2. Make a small change (fix a typo in a docstring, add a test, update a config)
3. Commit: `git commit -m "docs: fix typo in dataset docstring"`
4. Push: `git push -u origin feature/your-first-change`
5. Open a PR on GitHub and fill in the template

Read [CONTRIBUTING.md](../CONTRIBUTING.md) for the full PR workflow.

---

## Week 3+: Research Mode

From here you work more independently. Suggested next steps:

- Read the full [docs/ARCHITECTURE.md](ARCHITECTURE.md) to understand the codebase structure
- Run a baseline experiment end-to-end (see [docs/EXPERIMENTS.md](EXPERIMENTS.md))
- Explore the dataset setup in [docs/DATASETS.md](DATASETS.md)
- Review reproducibility requirements in [docs/REPRODUCIBILITY.md](REPRODUCIBILITY.md)
- Start an `exp/` branch for your first research question

---

## Tools Reference

| Tool | Purpose | Install / Docs |
|---|---|---|
| `ruff` | Linting + formatting (Python) | `pip install ruff` / [docs.astral.sh/ruff](https://docs.astral.sh/ruff) |
| `mypy` | Static type checking (Python) | `pip install mypy` / [mypy.readthedocs.io](https://mypy.readthedocs.io) |
| `pytest` | Testing framework | `pip install pytest` / [docs.pytest.org](https://docs.pytest.org) |
| `pre-commit` | Auto-run checks before commit | `pip install pre-commit` / [pre-commit.com](https://pre-commit.com) |
| `Hydra` | Config management | Already in deps / [hydra.cc](https://hydra.cc) |
| `Weights & Biases` | Experiment tracking | `pip install wandb` / [docs.wandb.ai](https://docs.wandb.ai) |
| `mise` | Runtime version management | [mise.jdx.dev](https://mise.jdx.dev) |

---

## Common First-Week Problems

| Problem | Likely cause | Fix |
|---|---|---|
| `command not found: python3.12` | Python version not installed | Install via `mise install python 3.12` or pyenv |
| `ModuleNotFoundError: No module named 'src'` | Package not installed | Run `pip install -e .` from repo root |
| `make dev` fails with permission error | venv not activated | Run `source .venv/bin/activate` first |
| `pre-commit` hooks run very slowly the first time | Downloading hook environments | Normal — subsequent runs are fast |
| `mypy` fails with "Module X has no attribute Y" | Missing type stubs | Run `pip install types-X` |
| CI passes locally but fails on GitHub | Different Python version or env | Check CI matrix in `.github/workflows/ci.yml` |
| `wandb: error: not logged in` | W&B not authenticated | Run `wandb login` and paste your API key |
| Git push rejected | Branch not up to date with main | Run `git fetch origin && git rebase origin/main` |

---

## Lab Communication

<!-- TODO: fill in the actual channels and contacts for your lab -->

| Channel | Purpose | Where to find it |
|---|---|---|
| Slack / Teams | Day-to-day questions | [TODO: link or instructions] |
| GitHub Issues | Bug reports, feature requests | This repository |
| Weekly meeting | Progress updates | [TODO: calendar link] |
| Supervisor | Blocked on research direction | [TODO: name and contact] |

**Who to ask:**
- Setup issues → lab Slack `#help` channel
- Research direction → your supervisor
- Code review → open a PR and request review

---

## External Resources

- [Ruff documentation](https://docs.astral.sh/ruff)
- [mypy documentation](https://mypy.readthedocs.io/en/stable/)
- [Weights & Biases quickstart](https://docs.wandb.ai/quickstart)
- [Hydra documentation](https://hydra.cc/docs/intro/)
- [pytest documentation](https://docs.pytest.org/en/stable/)
- [Real Python — Python type hints intro](https://realpython.com/python-type-checking/)
