.DEFAULT_GOAL := help

# ── Help ──────────────────────────────────────────────────────────────────────

.PHONY: help
help:  ## Show this help message
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}'

# ── Setup ─────────────────────────────────────────────────────────────────────

.PHONY: setup
setup:  ## Install package in editable mode (production deps)
	pip install -e .

.PHONY: dev
dev:  ## Install package with dev deps and set up pre-commit hooks
	pip install -e ".[dev]" && pre-commit install

# ── Code quality ──────────────────────────────────────────────────────────────

.PHONY: lint
lint:  ## Lint with ruff
	ruff check .

.PHONY: format
format:  ## Format with ruff
	ruff format .

.PHONY: type-check
type-check:  ## Type-check with mypy
	mypy src/

.PHONY: check
check: lint type-check  ## Run lint + type-check

# ── Tests ─────────────────────────────────────────────────────────────────────

.PHONY: test
test:  ## Run tests
	pytest tests/ -q

# ── Notebooks ─────────────────────────────────────────────────────────────────

.PHONY: nb
nb:  ## Launch JupyterLab in notebooks/
	jupyter lab notebooks/

.PHONY: nb-clean
nb-clean:  ## Strip outputs from all notebooks (run before committing)
	find notebooks/ -name "*.ipynb" -exec nbstripout {} +

# ── Clean ─────────────────────────────────────────────────────────────────────

.PHONY: clean
clean:  ## Remove Python build artifacts and caches
	find . -type f -name "*.pyc" -delete
	find . -type d -name "__pycache__" -exec rm -rf {} +
	find . -type d -name ".pytest_cache" -exec rm -rf {} +
	find . -type d -name ".mypy_cache" -exec rm -rf {} +
	find . -type d -name ".ruff_cache" -exec rm -rf {} +
