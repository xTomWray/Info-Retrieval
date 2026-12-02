# Contributing

Thank you for contributing to this project. Please read this document before opening a PR.

---

## Before You Start

Read [docs/ONBOARDING.md](docs/ONBOARDING.md) first — it covers environment setup, the CI pipeline,
and lab communication conventions. Come back here once you can run `make test` successfully.

---

## Branch Conventions

| Prefix | Purpose | Example |
|---|---|---|
| `feature/` | New functionality | `feature/add-transformer-model` |
| `fix/` | Bug fixes | `fix/dataloader-memory-leak` |
| `exp/` | Experiment branches (see below) | `exp/ablation-lr-schedule` |
| `docs/` | Documentation only | `docs/update-setup-guide` |
| `chore/` | Tooling, CI, dependencies | `chore/bump-ruff-version` |

---

## Commit Message Format

```
<type>: <short description>  (max 72 chars)

Optional body — explain *what* and *why*, not *how*.
```

**Types:** `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `perf`, `ci`, `analysis`, `data`

Examples:

```
feat: add cosine annealing scheduler
fix: clamp gradient norm before optimizer step
analysis: compare baseline vs transformer on CIFAR-10
data: add preprocessing script for ImageNet splits
```

---

## Opening a Pull Request

1. Sync with `main` before pushing: `git fetch origin && git rebase origin/main`
2. Push your branch: `git push -u origin <branch>`
3. Fill in the PR template — describe what changed, why, and how to test it
4. Ensure CI passes before requesting review
5. Address feedback with **new commits** — do not force-push during active review
6. Merge via **Squash & Merge** (default) once approved

---

## Code Style

Style is enforced automatically by pre-commit hooks (run `make dev` to install them).

| Language | Formatter | Linter | Type checker |
|---|---|---|---|
| Python | `ruff format` | `ruff check` | `mypy --strict` |
| TypeScript | `prettier` | `eslint` | `tsc --noEmit` |
| C++ | `clang-format` | — | — |

Run all checks locally before pushing:

```bash
pre-commit run --all-files
```

---

## Experiment Branches

`exp/` branches are for exploratory research and **may bypass some CI checks** with supervisor
approval. Rules:

- Create from the latest `main`
- Keep changes self-contained (no refactoring mixed with experiments)
- Document the hypothesis and outcome in the PR description
- Squash into `main` only if the experiment produced reusable code

---

## Getting Help

- Check [docs/ONBOARDING.md](docs/ONBOARDING.md) for common first-week problems
- Search existing GitHub issues before opening a new one
- Ask in the lab Slack/Teams channel (see ONBOARDING.md for the link)
- Tag your supervisor on the issue if it's blocking research progress
