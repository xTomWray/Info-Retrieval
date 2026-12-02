# Architecture

This file is the map of the repository. Read it before adding code, and update it in the
same change whenever a module, stage, command or directory is added or removed.

## Data flow

```
params.yaml ──► dvc.yaml stages ──► results/<experiment>/
  sources:        fetch@<source>       data/<source>/            (DVC cache)
                                       results/sources/<source>.json (git)
  runs:           manifest@<id>        manifest.json             (git)
                  retrieve@<id>        run.trec                  (DVC cache)
                                       metadata.yaml             (git)
                  evaluate@<id>        per_query.jsonl           (DVC cache)
                                       metrics.json              (git)
```

`dvc.lock` (git) records the hash of every input and output of every stage. A result is
the tuple: git commit, `dvc.lock`, and the files under `results/<experiment>/`.

## Components

| Path | Responsibility | Used by |
|---|---|---|
| `src/info_retrieval/cli.py` | The `ir` command. One subcommand per stage, plus `status`. All file layout decisions live here. | `dvc.yaml`, people, agents |
| `src/info_retrieval/sources.py` | Download pinned source data and convert it to the collection layout. Two kinds: `huggingface` (one converter function per dataset) and `tgpp` (3GPP specifications at explicit versions). | `ir fetch` |
| `src/info_retrieval/specdoc.py` | Parse one specification `.docx` into clauses with addresses `<spec>@<version>#<clause>`. | `sources.py` |
| `src/info_retrieval/collection.py` | Read collections (BEIR layout) and read/write TREC run files. | every stage |
| `src/info_retrieval/hashing.py` | SHA-256 of files and JSON objects; build and verify a data manifest. | `ir manifest`, `ir retrieve` |
| `src/info_retrieval/bm25.py` | BM25 retrieval (bm25s). | `ir retrieve` |
| `src/info_retrieval/evaluate.py` | Aggregate and per-query measures (ir-measures, trec_eval underneath). | `ir evaluate` |
| `src/info_retrieval/provenance.py` | Run metadata: platform, goal, commit, method, actor, data. | `ir retrieve` |
| `params.yaml` | Every tunable value. `sources` for datasets, `runs` for experiments. | DVC, `ir` |
| `dvc.yaml` | Stage graph, templated over `sources` and `runs`. | DVC |
| `experiments/<id>.yaml` | The record for one experiment: hypothesis, decision rule, status, reference numbers. | `ir status`, people |
| `tests/fixtures/toy/` | Five-document collection used by tests and the `smoke` run. | tests, `smoke` |
| `notebooks/` | marimo notebooks for analysis. They read `results/`; they never produce it. | people |

## Formats

- **Clause:** one heading and the body directly under it. A parsed specification is a
  `corpus.jsonl` whose `_id` is the clause address; `path` holds the titles of its ancestors,
  and tables are kept in the text as `| cell | cell |` lines. A repeated clause number gets a
  `~2` suffix.
- **Collection:** a directory with `corpus.jsonl` and `queries.jsonl` (`_id`, `text`, optional
  `title`, extra keys allowed) and `qrels.tsv` (query id, document id, grade).
- **Run:** TREC format, `qid Q0 docid rank score tag`, ties broken by document id.
- **Run metadata:** YAML laid out after the ir_metadata (PRIMAD) schema. It has not been
  validated against the official schema.

## Where new work goes

| To add | Do this | Do not |
|---|---|---|
| A parameter value or a new run of an existing method | Add or edit a key under `runs` in `params.yaml` and add `experiments/<id>.yaml` | Write a script |
| A dataset | Add a converter in `sources.py`, register it in `CONVERTERS`, add a key under `sources` | Commit data or add a download script |
| A specification or version | Add it under `specs` of a `tgpp` source in `params.yaml` | Download files by hand |
| A retrieval method | Add one module beside `bm25.py` returning a `Run`, and select it in `cmd_retrieve` | Add a framework or a base class before there are two methods |
| A measure | Add its ir-measures name to `measures` in `params.yaml` | Implement a metric by hand |
| A pipeline step | Add an `ir` subcommand and a stage in `dvc.yaml` | Add a file under `scripts/` |
| An analysis or figure | Add a marimo notebook that reads `results/` | Compute reported numbers in a notebook |

## Rules

- One implementation per job. Before writing a helper, search `src/info_retrieval/` for it.
- No module without a caller in `cli.py`. No function without a test.
- Stage commands print a few lines; details go to files.
- Relevance labels are never written by a language model.
