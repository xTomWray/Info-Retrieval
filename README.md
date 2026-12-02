# Info-Retrieval

<!-- MACC Lab | Stevens Institute of Technology -->

![CI](https://github.com/xTomWray/Info-Retrieval/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.12+-blue)
![License](https://img.shields.io/badge/license-MIT-green)

Research code for studying retrieval over complex technical specifications, starting with 3GPP.
Developed at the MACC Lab, Stevens Institute of Technology.

**Status:** skeleton only. The repository holds the package stub, tooling, and CI; no pipeline
stages or experiments have been added yet.

## Quickstart

```bash
make dev     # install the package, dev dependencies, and pre-commit hooks
make check   # ruff + mypy --strict
make test    # pytest
```

## Layout

```
configs/      # experiment configuration
docs/         # project documentation
notebooks/    # analysis notebooks
src/info_retrieval/   # importable package
tests/unit/   # tests
```

## Documentation

| Document | Description |
|---|---|
| [docs/REPRODUCIBILITY.md](docs/REPRODUCIBILITY.md) | What must be recorded before a result is reported |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Branch, commit, and pull-request conventions |

## License

Released under the [MIT License](LICENSE).
