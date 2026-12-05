# Architecture

This file is the map of the repository. Read it before adding code, and update it in the
same change whenever a module, stage, command or directory is added or removed.

## Data flow

```
params.yaml ──► dvc.yaml stages ──► results/<experiment>/
  sources:        fetch@<source>       data/<source>/            (DVC cache)
                                       results/sources/<source>.json (git)
                  check_parse          results/sources/gsma_3gpp_parse_check.json  (git)
                                       results/sources/gsma_3gpp_parse_sample.jsonl (git)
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
| `src/info_retrieval/cli.py` | The `ir` command. One subcommand per stage (`fetch`, `check-parse`, `manifest`, `retrieve`, `evaluate`), plus `status`. All file layout decisions live here. | `dvc.yaml`, people, agents |
| `src/info_retrieval/sources.py` | Download pinned source data (named files only) and convert it to the collection layout. Two kinds: `huggingface` (one converter function per dataset: `telco_dpr`, `gsma_3gpp`) and `tgpp` (3GPP specifications at explicit versions; a version the archive has only as `.doc` is parsed from the file listed under `mirror`: the GSMA/3GPP mirror's original `.docx` when it has one, its `raw.md` only when no `.docx` exists anywhere). Each document records its `origin` and an `audit` of the `.docx`. | `ir fetch` |
| `src/info_retrieval/specdoc.py` | Parse one specification into clauses with addresses `<spec>@<version>#<clause>`: `parse` reads a `.docx` (headings: styles `Heading n` and 3GPP's `Hn`; text: runs, including those in smart tags, content controls, simple fields, hyperlinks and tracked insertions), `parse_markdown` a GSMA/3GPP `raw.md`; same record, `parser` says which. `audit` lists a `.docx`'s paragraph styles and any text `parse` leaves out. `compare` and `sample` check one parse against the other. | `sources.py`, `ir check-parse` |
| `src/info_retrieval/collection.py` | Read collections (BEIR layout; the indexed text is the run's `fields` joined) and read/write TREC run files. | every stage |
| `src/info_retrieval/hashing.py` | SHA-256 of files and JSON objects; build and verify a data manifest. | `ir manifest`, `ir retrieve` |
| `src/info_retrieval/bm25.py` | BM25 retrieval (bm25s), optional Snowball stemming (PyStemmer). | `ir retrieve` |
| `src/info_retrieval/evaluate.py` | Aggregate and per-query measures (ir-measures, trec_eval underneath). | `ir evaluate` |
| `src/info_retrieval/provenance.py` | Run metadata: platform, goal, commit, method, actor, data. | `ir retrieve` |
| `params.yaml` | Every tunable value. `sources` for datasets, `runs` for experiments: `data`, `k`, `fields` (corpus keys to index), `bm25` (`k1`, `b`, `method`, `stopwords`, `stemmer`), `measures`. | DVC, `ir` |
| `dvc.yaml` | Stage graph, templated over `sources` and `runs`. | DVC |
| `experiments/<id>.yaml` | The record for one experiment (`p0_*`: checks of the pipeline itself): hypothesis, decision rule, status, reference numbers, and the pre-registered `grid` when it has several runs. Run `<id>__<variant>` is a grid cell of `<id>` and uses this file. | `ir status`, people |
| `tests/fixtures/toy/` | Five-document collection used by tests and the `smoke` run. | tests, `smoke` |
| `notebooks/` | marimo notebooks for analysis. They read `results/`; they never produce it. | people |

## Formats

- **Clause:** one heading and the body directly under it. A parsed specification is a
  `corpus.jsonl` whose `_id` is the clause address; `path` holds the titles of its ancestors,
  and tables are kept in the text as `| cell | cell |` lines. A repeated clause number gets a
  `~2` suffix. `parser` is `docx` or `gsma_md`.
- **Parse check:** `results/sources/<source>_parse_check.json` holds, per spec@version in both
  parses, clause counts, matched and unmatched clause numbers (lists capped at 50; each
  unmatched clause with the matched clause before it, what the other parse has next, and
  which clause of the other parse holds its heading as body text), title
  mismatches, the text-length ratio distribution and table counts; `_parse_sample.jsonl` holds
  12 matched clauses side by side, 400 characters each. Thresholds are `sources.<source>.check`.
- **Collection:** a directory with `corpus.jsonl` and `queries.jsonl` (`_id`, `text`, optional
  `title`, extra keys allowed), `qrels.tsv` (query id, document id, grade) for the `test` split,
  and optionally `qrels_<split>.tsv` for other splits. A run indexes the non-empty values of its
  `fields`, in order, joined by newlines; queries always use `text`. `queries.jsonl` holds the
  queries of every split.
- **Telco-DPR corpus row:** `_id`, `text` (may be empty), `section`, `document`, `release`,
  `table` (raw table or ""), `table_summary` (or ""). `qrels_train.tsv` is the train split.
- **Scores:** `metrics.json` is `{split: {measure: value}}`; each `per_query.jsonl` row has
  `split`, `query_id`, `measure`, `value`. `ir status` shows the `test` split.
- **Run:** TREC format, `qid Q0 docid rank score tag`, ties broken by document id.
- **Run metadata:** YAML laid out after the ir_metadata (PRIMAD) schema. It has not been
  validated against the official schema.

## Where new work goes

| To add | Do this | Do not |
|---|---|---|
| A parameter value or a new run of an existing method | Add or edit a key under `runs` in `params.yaml` and add `experiments/<id>.yaml` | Write a script |
| A grid cell of an existing experiment | Add `runs.<id>__<variant>` in `params.yaml` (YAML anchors keep it short) and declare it in the `grid` of `experiments/<id>.yaml` before it runs | Add an experiment file per cell |
| A split | Write `qrels_<split>.tsv` in the converter; `ir evaluate` scores every qrels file | Filter queries per split |
| A dataset | Add a converter in `sources.py`, register it in `CONVERTERS`, add a key under `sources` | Commit data or add a download script |
| A specification or version | Add it under `specs` of a `tgpp` source in `params.yaml`; if 3GPP has only a `.doc`, add the mirror's `original/…docx` under `mirror.files` (a `raw.md` only if no `.docx` exists) | Download files by hand |
| A parser check of another document | Add its mirror `raw.md` under `sources.gsma_3gpp.files` and the same version under `specs` of `nas_specs` | Compare different versions |
| A retrieval method | Add one module beside `bm25.py` returning a `Run`, and select it in `cmd_retrieve` | Add a framework or a base class before there are two methods |
| A measure | Add its ir-measures name to `measures` in `params.yaml` | Implement a metric by hand |
| A pipeline step | Add an `ir` subcommand and a stage in `dvc.yaml` | Add a file under `scripts/` |
| An analysis or figure | Add a marimo notebook that reads `results/` | Compute reported numbers in a notebook |

## Rules

- One implementation per job. Before writing a helper, search `src/info_retrieval/` for it.
- No module without a caller in `cli.py`. No function without a test.
- Stage commands print a few lines; details go to files.
- Relevance labels are never written by a language model.
