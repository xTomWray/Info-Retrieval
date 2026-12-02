# Info-Retrieval

<!-- MACC Lab | Stevens Institute of Technology -->

![CI](https://github.com/xTomWray/Info-Retrieval/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.12+-blue)
![License](https://img.shields.io/badge/license-MIT-green)

Research code for studying retrieval over complex technical specifications, starting with 3GPP.
Developed at the MACC Lab, Stevens Institute of Technology.

**Status:** the audit pipeline is in place (fetch, manifest, retrieve, evaluate) with a BM25
baseline. `ir status` lists every experiment and its state.

## Quickstart

```bash
make dev      # locked environment (uv) and pre-commit hooks
make repro    # run every pipeline stage that is out of date
make status   # one line per experiment
make check && make test
```

## Documentation

| Document | Description |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, data flow, and where new work goes |
| [docs/REPRODUCIBILITY.md](docs/REPRODUCIBILITY.md) | What is recorded for each run and how to rerun it |
| [AGENTS.md](AGENTS.md) | Commands and rules for coding agents |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Branch, commit, and pull-request conventions |

## License

Released under the [MIT License](LICENSE).
