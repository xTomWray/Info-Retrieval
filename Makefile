.DEFAULT_GOAL := help

# ── Help ──────────────────────────────────────────────────────────────────────

.PHONY: help
help:  ## Show this help message
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}'

# ── Setup ─────────────────────────────────────────────────────────────────────

.PHONY: dev
dev:  ## Install the locked environment and pre-commit hooks (needs uv)
	uv sync --locked --extra dev && uv run pre-commit install

# ── Code quality ──────────────────────────────────────────────────────────────

.PHONY: check
check:  ## Lint, format check and type-check
	uv run ruff check . && uv run ruff format --check . && uv run mypy src/ prettyview/

.PHONY: test
test:  ## Run tests
	uv run pytest tests/ -q

# ── Experiments ───────────────────────────────────────────────────────────────

.PHONY: repro
repro:  ## Run every pipeline stage that is out of date
	uv run dvc repro

.PHONY: status
status:  ## One line per experiment: state and headline numbers
	uv run ir status

.PHONY: nb
nb:  ## Open the marimo notebook editor
	uv run marimo edit notebooks/

# ── Clean ─────────────────────────────────────────────────────────────────────

.PHONY: clean
clean:  ## Remove Python build artifacts and caches
	find . -type f -name "*.pyc" -delete
	find . -type d -name "__pycache__" -exec rm -rf {} +
	find . -type d -name ".pytest_cache" -exec rm -rf {} +
	find . -type d -name ".mypy_cache" -exec rm -rf {} +
	find . -type d -name ".ruff_cache" -exec rm -rf {} +
