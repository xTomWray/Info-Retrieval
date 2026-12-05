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
                  check_tables         results/sources/nas_specs_table_check.json  (git)
                                       results/sources/nas_specs_table_sample.jsonl (git)
                  eval_tables          results/sources/nas_specs_table_eval.json   (git)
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
| `src/info_retrieval/cli.py` | The `ir` command. One subcommand per stage (`fetch`, `check-parse`, `check-tables`, `eval-tables`, `manifest`, `retrieve`, `evaluate`), plus `status`. All file layout decisions live here. | `dvc.yaml`, people, agents |
| `src/info_retrieval/sources.py` | Download pinned source data (named files only) and convert it to the collection layout. Two kinds: `huggingface` (one converter function per dataset: `telco_dpr`, `gsma_3gpp`) and `tgpp` (3GPP specifications at explicit versions; a version the archive has only as `.doc` is parsed from the file listed under `mirror`: the GSMA/3GPP mirror's original `.docx` when it has one, its `raw.md` only when no `.docx` exists anywhere). Each document records its `origin` and an `audit` of the `.docx`. | `ir fetch` |
| `src/info_retrieval/specdoc.py` | Parse one specification into clauses with addresses `<spec>@<version>#<clause>`: `parse` reads a `.docx` (headings: styles `Heading n` and 3GPP's `Hn`; text: runs, including those in smart tags, content controls, simple fields, hyperlinks and tracked insertions), `parse_markdown` a GSMA/3GPP `raw.md`; same record, `parser` says which. `audit` lists a `.docx`'s paragraph styles and any text `parse` leaves out. `compare` and `sample` check one parse against the other. `read_cell` reads one cell back from the file through its locator. | `sources.py`, `ir check-parse` |
| `src/info_retrieval/tables.py` | Table records: grid cells with spans from `w:gridSpan`/`w:vMerge` (`from_docx`) or from pipe tables (`from_markdown`), nested tables, header and NOTE rows, caption binding (`bind`), the one retrieval rendering (`render`), and in-text references (`references`); the retrieval `units` of tables; and, for the table metrics, cell-lookup `probes`, `near_duplicates`, `faults` and `answerable`. Holds the `.docx` text primitive `text_of`. | `specdoc.py`, `ir check-tables`, `ir eval-tables` |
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
  `corpus.jsonl` whose `_id` is the clause address; `path` holds the titles of its ancestors.
  Each table stands in the text where it occurs as a `[<table address>]` line followed by its
  rendering; `table_ids` lists them and `tables` counts the top-level ones. A repeated clause
  number gets a `~2` suffix. `parser` is `docx` or `gsma_md`.
- **Table record** (`tables.jsonl` beside `corpus.jsonl`): `_id` is `<spec>@<version>#table:<label>`
  for a table with a "Table x: title" caption just before it, `#figure:<label>` for a table
  with a "Figure x: title" caption just after it (3GPP draws bit layouts as tables), else
  `<clause address>/table~<n>` (n-th uncaptioned table of the clause); a repeated label gets
  `~2`. A nested table is `<cell address>/table~<k>`, with `parent` set and kind `nested`.
  Fields: `spec`, `version`, `release`, `clause` (owning clause address, `#preamble` before the
  first heading), `label`, `kind` (`table`, `figure`, `uncaptioned`, `nested`), `title`,
  `n_rows`, `n_cols` (grid columns), `header_rows` (leading rows marked `tblHeader` or all in
  style TAH; row 1 of a bit layout), `layout` (`bits` when row 1 reads 8..1, else `grid`),
  `absent` (grid positions a row declares empty with `w:gridBefore`/`w:gridAfter`), `tiles`
  (cells and absent positions cover the grid exactly once), `notes` (full-width TAN cells), `cells`
  (`row`, `col` 1-based top-left grid coordinates, `rowspan`, `colspan`, `header`, `text`; a
  nested table stands in its cell's text as `[table~k]`), `parser`, `source`, `locator`.
  Markdown records have every cell 1x1, `spans_known: false`, and `continuation` when the
  first row is empty (the converter splits a table at page breaks).
- **Addresses and locators:** a cell is `<table address>/r<row>c<col>`. `source` is
  `{file, sha256}` of the parsed file (the member of the 3GPP zip or the mirror file; the
  document's `origin` in `source.json` says where it came from). A clause `locator` is
  `{block, blocks: [first, last], bookmarks}`: body blocks (paragraphs and tables counted
  together) from its heading to the block before the next heading, and the heading's Word
  bookmarks. A table `locator` is `{block, table_index, caption_block, clause}`;
  `table_index` counts every `w:tbl` of the document in order, nested ones included, so
  (sha256, table_index, row, col) reads a cell back (`specdoc.read_cell`). The Markdown path
  uses `{line, lines}` and `{lines, caption_line}` (1-based lines of `raw.md`). A future viewer
  can render one spec@version to HTML with an anchor per clause, table and cell from these.
- **Rendering:** a bit layout lists each row as `<octet label>: bits 8–5: <field>; bit 4: …`.
  Every other table is a pipe grid in which a spanned cell's text is repeated in each grid
  position it covers: every row then reads on its own, columns stay under their header, and
  no cell is lost (the old rendering collapsed equal neighbours and lost spans).
- **Table check:** `results/sources/nas_specs_table_check.json` holds per document the
  records by kind, bound captions, unbound Table captions, uncaptioned tables with their
  clause, duplicate labels, references and dangling ones, span and nesting counts, pass flags
  for `sources.nas_specs.table_check.rule`, and for documents in the mirror the table counts
  by clause where they differ. `_table_sample.jsonl` holds a few tables per type by eye.
- **Table retrieval units** (`tables.units`, chosen in `experiments/p2_table_extraction.yaml`):
  one unit per data row of a grid table, holding an address line
  `TS <spec> version <version> clause <number> <clause title>`, the caption line, the header
  rows and that row; a bit layout or a table without data rows is one unit; change-history
  tables give none. Unit id `<table address>/r<row>`. `params.yaml` `tables.unit: table` is the
  kept alternative (one unit per table). The address line is what separates copies of a table
  across versions.
- **Table metrics:** `results/sources/nas_specs_table_eval.json` holds, per split of
  `params.yaml` `tables.split` (dev, held-out, extra held-out), structure fidelity, the
  cell-lookup probe scores (table-level Success@1/@5, MRR@10, answerable-from-unit), the same
  on probes whose table has a near-duplicate, rendered size and the locator round trip.
  `experiments/p2_table_extraction.yaml` defines them and logs each change against them.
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
| A table layout or table field | Change `tables.py` (`from_docx`, `render`) and its test; the check and sample pick it up | Format tables anywhere else |
| A pipeline step | Add an `ir` subcommand and a stage in `dvc.yaml` | Add a file under `scripts/` |
| An analysis or figure | Add a marimo notebook that reads `results/` | Compute reported numbers in a notebook |

## Rules

- One implementation per job. Before writing a helper, search `src/info_retrieval/` for it.
- No module without a caller in `cli.py`. No function without a test.
- Stage commands print a few lines; details go to files.
- Relevance labels are never written by a language model.
