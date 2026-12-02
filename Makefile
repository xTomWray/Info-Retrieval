PROJECT_NAME = project_name  # TODO: replace with your package/project name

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
test:  ## Run unit tests (fast)
	pytest tests/unit/ -q

.PHONY: test-all
test-all:  ## Run all tests (unit + integration)
	pytest tests/ -q

# ── Experiments ───────────────────────────────────────────────────────────────

.PHONY: train
train:  ## Train a model  [cfg=experiment/my_exp]
	python train.py $(if $(cfg),--config-name $(cfg),)

.PHONY: eval
eval:  ## Evaluate a checkpoint  [ckpt=outputs/.../best.ckpt]
	python eval.py $(if $(ckpt),eval.checkpoint=$(ckpt),)

.PHONY: sweep
sweep:  ## Hydra multirun sweep  [args="model.lr=1e-3,1e-4 seed=0,1"]
	python train.py --multirun $(args)

# ── Data ──────────────────────────────────────────────────────────────────────

.PHONY: data
data:  ## Download and preprocess all datasets
	python scripts/download.py --dataset all && python scripts/preprocess.py --dataset all

# ── Notebooks ─────────────────────────────────────────────────────────────────

.PHONY: nb
nb:  ## Launch JupyterLab in notebooks/
	jupyter lab notebooks/

.PHONY: nb-clean
nb-clean:  ## Strip outputs from all notebooks (run before committing)
	find notebooks/ -name "*.ipynb" -exec nbstripout {} +

# ── TypeScript (active if package.json exists) ────────────────────────────────

ifneq ($(wildcard package.json),)
.PHONY: ts-install
ts-install:  ## Install Node dependencies
	npm install

.PHONY: ts-lint
ts-lint:  ## Lint TypeScript with ESLint
	npx eslint .

.PHONY: ts-format
ts-format:  ## Format TypeScript with Prettier
	npx prettier --write .

.PHONY: ts-type-check
ts-type-check:  ## Type-check TypeScript with tsc
	npx tsc --noEmit

.PHONY: ts-test
ts-test:  ## Run TypeScript tests
	npm test
endif

# ── C++ (active if CMakeLists.txt exists) ─────────────────────────────────────

ifneq ($(wildcard CMakeLists.txt),)
.PHONY: cpp-configure
cpp-configure:  ## Configure CMake build
	cmake -B build -DCMAKE_BUILD_TYPE=Release

.PHONY: cpp-build
cpp-build: cpp-configure  ## Build C++ project
	cmake --build build --parallel

.PHONY: cpp-test
cpp-test: cpp-build  ## Run C++ tests via CTest
	ctest --test-dir build --output-on-failure

.PHONY: cpp-clean
cpp-clean:  ## Remove C++ build artifacts
	rm -rf build/
endif

# ── Clean ─────────────────────────────────────────────────────────────────────

.PHONY: clean
clean:  ## Remove Python, TypeScript, and C++ build artifacts and caches
	find . -type f -name "*.pyc" -delete
	find . -type d -name "__pycache__" -exec rm -rf {} +
	find . -type d -name ".pytest_cache" -exec rm -rf {} +
	find . -type d -name ".mypy_cache" -exec rm -rf {} +
	find . -type d -name ".ruff_cache" -exec rm -rf {} +
ifneq ($(wildcard package.json),)
	rm -rf node_modules/ dist/ coverage/
endif
ifneq ($(wildcard CMakeLists.txt),)
	rm -rf build/
endif
