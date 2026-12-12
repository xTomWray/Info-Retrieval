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
                  check_toc            results/sources/nas_specs_toc_check.json    (git)
  census:         census               results/e1_collision_census/metrics.json,
                                       pairs_sample.jsonl, minimal_pairs.jsonl   (git)
  pairs:          pairs                results/e2_pair_test/pairs.json (git), queries.jsonl (DVC cache)
                  pairs_run@<name>     results/e2_pair_test/<name>/metrics.json,
                  gpu_pairs@<name>     failures_sample.jsonl (git), rankings.npz (DVC cache)
                  gpu_hybrid@<name>
                  gpu_embed@<model>    results/e2_pair_test/embeddings/<model>/ (DVC cache),
                                       embeddings/<model>.json (git)
                  check_tables         results/sources/nas_specs_table_check.json  (git)
                                       results/sources/nas_specs_table_sample.jsonl (git)
                                       results/sources/nas_specs_table_fidelity.json (git)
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
| `src/info_retrieval/cli.py` | The `ir` command: argument parsing and dispatch only. `COMMANDS` maps each stage's subcommand to a function in the module that owns its logic (`fetch`, `lock-hashes`: `sources`; `check-parse`, `check-tables`, `check-toc`: `checks`; `census`: `census`; `pairs-build`, `pairs-embed`, `pairs-run`, `pairs-check`: `pairtest`; `manifest`: `hashing`; `retrieve`: `bm25`; `evaluate`: `evaluate`), so no stage depends on this file and editing it re-runs nothing. Its own commands: `status` (train-split numbers where a run has a train split; test numbers labelled report only), `queue`, `gpu-resume`. | `dvc.yaml`, people, agents |
| `src/info_retrieval/layout.py` | Where things are: `PARAMS`, `EXPERIMENTS`, `RESULTS`, `load_run_params`, `load_spec`, `write_json`, `read_jsonl`, `capped`. All file layout decisions live here. | every stage |
| `src/info_retrieval/checks.py` | The checks of our own parses: `check_parse` (ours against the GSMA/3GPP mirror), `check_tables` (table records, with the independent fidelity check), `check_toc` (clauses against each document's own table of contents). | `ir check-parse`, `ir check-tables`, `ir check-toc` |
| `src/info_retrieval/sources.py` | Download pinned source data (named files only) and convert it to the collection layout. Two kinds: `huggingface` (one converter function per dataset: `telco_dpr`, `gsma_3gpp`) and `tgpp` (3GPP specifications at explicit versions; a version the archive has only as `.doc` is parsed from the file listed under `mirror`: the GSMA/3GPP mirror's original `.docx` when it has one, its `raw.md` only when no `.docx` exists anywhere). Each document records its `origin` and an `audit` of the `.docx`. Downloads retry 429, 5xx and timeouts with backoff (honouring Retry-After); a non-hash revision must resolve to a commit; every download must match `sources.lock.json`; a version with no file, several files or no clause fails the fetch unless listed under `allow_empty`. `.docx` tables of contents go to `toc.jsonl`. | `ir fetch`, `ir lock-hashes` |
| `src/info_retrieval/specdoc.py` | Parse one specification into clauses with addresses `<spec>@<version>#<clause>`: `parse` reads a `.docx` (headings: styles `Heading n` and 3GPP's `Hn`; text: runs, including those in the containers `TEXT_CONTAINERS` — hyperlink, smartTag, sdt, ins, moveTo, fldSimple, customXml; deletions and moved-from text excluded; a numbered heading typed with a space is split like one with a tab), `parse_markdown` a GSMA/3GPP `raw.md`; same record, `parser` says which. `audit` lists a `.docx`'s paragraph styles, any text `parse` leaves out and space-numbered headings; `toc` reads the document's own table of contents. `compare` and `sample` check one parse against the other. `table_elements` lists a file's tables in `table_index` order. | `sources.py`, `ir check-parse`, `ir check-toc` |
| `src/info_retrieval/tables.py` | Lossless table records: grid cells with spans (`from_docx`; `from_markdown` for pipe tables), each cell's paragraphs (`paragraph`: text, marks, objects, style), nested tables, header and NOTE rows, caption binding (`bind`), in-text references (`reference_matches`). Two views: `to_html` (lossless; `from_html` reads it back) and `render` (lossy, inside clause text). For the fidelity check, an independent XML reader (`source_cells`, `source_inventory`) and `stored_inventory`, `round_trip`. Holds the `.docx` text primitive `text_of`. | `specdoc.py`, `ir check-tables` |
| `src/info_retrieval/census.py` | E1 collision census: clause and table units with exclusions, token classes (NUMBER, MODAL, IDENTIFIER, REFERENCE, OTHER) and the masked normalisation, the axes of a pair (release aligned / moved, spec, scope), MinHash LSH candidates, token similarity and diff, harmful versus confusable, shares, groups and the candidate-recall check. Rules in `experiments/e1_collision_census.yaml`. | `ir census` |
| `src/info_retrieval/runqueue.py`, `gpu/queue/`, `.github/workflows/gpu.yml`, `gpu-switch.yml`, `tools/windows/` | GPU queue (`docs/GPU_RUNNER.md`): `ir queue <name>` runs the configurations of `gpu/queue/<name>.yaml` in order (`set`: dotted `params.yaml` keys written with ruamel in the file's own layout, then `dvc repro <stage>`; `stage` may list several targets or be `*`, every stage not `gpu_*` or `pairs_followup@*` (`cpu_stages`), and `single_item` drops `--with-deps`), one commit and bucket sync each, its record in `gpu/runs/<queue>/<id>.json` (`record_path`; one file per branch), each `dvc repro` capped at the queue's `threads` (`thread_caps`); a queue with `cpu: true` skips the GPU check;  before each it skips one already committed and stops on the flag `gpu/ENABLED` of branch `gpu-control` (soft stop), the time window (GitHub's clock) or a busy GPU (median utilisation of 3 samples, free memory; the reading is recorded). `outcome` gives the summary's first line (`N of M configurations ran`), the warning when nothing ran, and the exit rule (red only for a manual live run that ran nothing because the GPU was busy). `run` holds the decisions with every effect injected (`Hooks`); `Effects` are the real ones. `gpu.yml` runs it on the self-hosted runner (`self-hosted, linux, gpu`) when a branch `gpu-run/<queue>/<id>` is pushed (`branch_queue`) or on a manual run (which first creates such a branch), committing to that branch only and opening the pull request to main (`pull_request`), or on ubuntu-latest; `ir relock` (`relock`) merges main into a result branch taking main's `dvc.lock`, so one push re-records the branch's stages; `gpu-switch.yml` sets the flag and, switched on, restarts every pending branch (`pending`, `resume`, `ir gpu-resume`); `tools/windows/*.cmd` start and stop the runner service (hard stop). | people, `gpu.yml` |
| `src/info_retrieval/pairtest.py` | E2 pair test: the haystack (E1's in-scope clause units, `plain` or `addressed` with a header line), pair tiers, groups, cap and dev/held-out split, the mechanical queries (content window, shared window with address cues, ambiguous), ranking by any score function (BM25 full scores, embedding matrix product, reciprocal rank fusion) with pessimistic ranks of both members, the registered measures and bootstrap CIs, the failure sample, and the readings of H1-H3 from committed replicates. The dense follow-up: `spans` (where each pair's first difference lies in each dense model's tokens; stage `pairs_spans`), `followup` (conditional accuracy, in / beyond the encoded span, the gold's rank distribution; in `metrics.json`, or `followup.json` for runs made before it, stage `pairs_followup`), `chunk` and `best_window` (the `chunked` / `addressed_chunked` unit types, max over windows), `precision_check` (fp16 against fp32). Rules in `experiments/e2_pair_test.yaml`. | `ir pairs-build`, `ir pairs-run`, `ir status`, `notebooks/e2_pairs.py` |
| `src/info_retrieval/resolver.py` | E3 collision-aware resolver: `resolve(query, candidates)` groups the retrieved units into near-identical families (E1's masked similarity >= 0.90, computed on the fly with a cache, `Pairs`), and on the top-1's family applies the address parser (`PATTERNS`: spec, release, version, clause; mentions quoted in the members' text ignored), then the diff-token rule, else returns `ambiguous` with the classified difference (`classify`). `resolve_stage` (stage `resolve`) re-runs E2's BM25 addressed_chunked retrieval on E2's primary W 24 queries and a control set of clauses without a near-identical partner (`partnered`, `control_queries`), and writes the measures, A1-A4 readings and a failure sample by address. Rules in `experiments/e3_resolver.yaml`. That resolver is kept as `resolve_e3`; `resolve` is now E3b's (`experiments/e3b_resolver.yaml`, stage `resolve_b`): families over all of the top k, address constraints (quoted mentions found by their neighbouring tokens) and phrase constraints across families, the best-ranked consistent candidate, ambiguous only when its family keeps more than one content class (`content_class`: the masked token sequence); output decision, chosen addresses, classes with their addresses, diff and the constraints parsed; `outcome_b` / `measure_b` score by address, content class and cue. | `ir resolve`, `ir resolve-b`, `ir status`, `notebooks/e3_resolver.py` |
| `src/info_retrieval/consistent.py` | E3c: the consistent set C(q) of a query (`Index`, `consistent`: every unit holding the query's window verbatim, with the cue's address fields for an address query), whether a window is contiguous in both members of its pair (`contiguous`), scoring of a resolver's decision against C(q)'s content classes (`score`: exact set, class precision / recall, over- and under-inclusion, baseline, ceiling), measures, C1-C3 and stage `resolve_c`. Kept apart from `resolver.py` so that E3's and E3b's stages are not re-run. Rules in `experiments/e3c_resolver.yaml`. | `ir resolve-c`, `ir status` |
| `src/info_retrieval/dense.py` | Dense embeddings (sentence-transformers) at a pinned revision with the prompts in `params.yaml`, normalised, one truncation length; records device, dtype, dimension, versions and the sha256 of every model file. Needs the `gpu` dependency group; imported only inside the commands that use it. `load` requires CUDA unless told `cpu` and prints each step; `diagnose` runs the checks of `gpu/queue/diagnose.yaml` (system, driver, `cuInit`, torch, CUDA, the model), each in its own process, in the project environment and in candidate virtual environments. | `ir pairs-embed`, `ir pairs-check`, `ir queue diagnose` |
| `src/info_retrieval/collection.py` | Read collections (BEIR layout; the indexed text is the run's `fields` joined) and read/write TREC run files. | every stage |
| `src/info_retrieval/hashing.py` | SHA-256 of files and JSON objects; build and verify a data manifest. | `ir manifest`, `ir retrieve` |
| `src/info_retrieval/bm25.py` | BM25 retrieval (bm25s), optional Snowball stemming (PyStemmer). | `ir retrieve` |
| `src/info_retrieval/evaluate.py` | Aggregate and per-query measures (ir-measures, trec_eval underneath). | `ir evaluate` |
| `src/info_retrieval/provenance.py` | Run metadata: platform, goal, commit, method, actor, data. | `ir retrieve` |
| `params.yaml` | Every tunable value. `sources` for datasets, `runs` for experiments: `data`, `k`, `fields` (corpus keys to index), `bm25` (`k1`, `b`, `method`, `stopwords`, `stemmer`), `measures`. | DVC, `ir` |
| `dvc.yaml` | Stage graph, templated over `sources`, `runs` and `pairs`. A stage named `gpu_*` needs the GPU runner: `experiments.yml` leaves it out and only a GPU queue runs it. | DVC |
| `experiments/<id>.yaml` | The record for one experiment (`p0_*`: checks of the pipeline itself): hypothesis, decision rule, status, reference numbers, and the pre-registered `grid` when it has several runs. Run `<id>__<variant>` is a grid cell of `<id>` and uses this file. | `ir status`, people |
| `tests/fixtures/toy/` | Five-document collection used by tests and the `smoke` run. | tests, `smoke` |
| `notebooks/` | marimo notebooks for analysis. They read `results/`; they never produce it. | people |
| `docs/model/` | SysML v2 textual model of the system (`InfoRetrieval.sysml`), its metadata conventions (`Conventions.sysml`: storage, status, implementation), its declared views (`Views.sysml`) and the configuration values it shows (`Config.sysml`, generated: never edit it by hand). `SYNC.md` names the commit of `main` the model reflects. The model is maintained on the `prettyview` branch by the PrettyView agent, not by research pull requests. Short names such as `<'A3'>` are the ids of the hand-drawn diagrams. `VALIDATION.md` records what the validating tools reported. | `.github/workflows/model.yml`, people |
| `prettyview/` | PrettyView, a standalone renderer kept apart from this project (no import from `info_retrieval`, no knowledge of the model): draws the model's own `view` usages as print-quality SVG from a validator's JSON export, its library-references file and a stamp (`python -m prettyview stamp`) binding them to the validator and the sha256 of the `.sysml` sources. User metadata, compartments and the theme are set by a JSON config (`docs/model/prettyview.json`). Standard library only. Modules: `export` (reading and stamping), `model` (the export as a model), `style` (config mappings), `diagram` (what is drawn), `views` (one builder per view kind: general views with compartments, composition, typing and specialization; interconnection views of one part def, or of several exposed parts with their items; action flow views with pins, flows, bindings, successions, start and done, decide, merge, fork and join with guards, and the nested bodies the view exposes), `layout` (sizes and placement), `routing` (edges and labels), `check` (overlaps, lines through boxes, labels on lines or off their edge, crossings, size), `theme` (every colour, width, radius and font: `mono`, `modern`, `modern-dark`), `draw` (SVG), `cli`. `layout_elk` is the second layout backend, the default for action flow views (`builtin` for the others; `"layout"` in the config or per view overrides): it hands placement and routing to ELK's layered algorithm through `prettyview/elk/layout.js` (Node, elkjs pinned in `prettyview/elk/package-lock.json`, installed with `npm ci --prefix prettyview/elk`) and records the engine's version and integrity hash in each figure. | `.github/workflows/model.yml`, people |
| `docs/model/gen_config.py` | Writes `docs/model/Config.sysml` from `params.yaml` (pinned source revisions and versions, the working baseline run's BM25 parameters and measures, the parser-check thresholds; the baseline run is the one named in the outcome of `experiments/e0_telco_dpr_bm25.yaml`). `--check` fails when the committed file differs, so the figures' numbers cannot drift from `params.yaml`. | `.github/workflows/model.yml`, `tests/unit/test_model_config.py` |
| `docs/model/views/` | The figures of the model's views, as PrettyView draws them from the validated export: `<view>.svg` (screen preset, `modern` theme; used by the status page), `<view>.paper.svg` (IEEE double column, `modern`) and `<view>.mono.svg` (double column, black and white). CI fails when they differ from a fresh rendering; a paper figure too large for a page is reported, not failed. | people, papers |
| `.github/workflows/model.yml` | Kept apart from `ci.yml`, which never lints, type-checks or tests PrettyView or the model (pyproject excludes them from ruff; their tests skip unless `PRETTYVIEW_TESTS=1`), so they cannot fail a research pull request. Runs on pull requests and pushes (to `main` or `prettyview`) that touch PrettyView's paths (GitHub's path filter, so research pull requests do not show it; a `prettyview` change outside those paths is run by hand), and on demand: lints, type-checks and tests PrettyView, checks `Config.sysml` against `params.yaml`, validates `docs/model/*.sysml` with SysML2Tools and OpenSysML (pinned), exports and stamps the model, draws every view with PrettyView (`--check`) and fails if `docs/model/views/` differs; also renders every view with both tools for comparison. Outputs, PDFs included, are a workflow artifact. | CI |

## Workflows

| Workflow | Runs on | Does |
|---|---|---|
| `ci.yml` (CI) | every pull request into `main` (hosted; the only automatic hosted workflow) | One job: lint, format check, type-check, tests with coverage (uv cache keyed on `uv.lock`). Only when `dense.py`, `pairtest.py`, `pyproject.toml`, `uv.lock` or `ci.yml` changed against the base, it also installs the `gpu` group, loads every pinned dense model with its prompts and runs `ir pairs-check bge_small` (300 units; writes nothing under `results/`). |
| `experiments.yml` (Experiments) | on demand only (hosted) | `dvc repro` of every stage not named `gpu_*`, commits `dvc.lock` and `results/` to the branch, copies the DVC cache to the bucket. Normally the same run happens on the owner's PC: queue `gpu/queue/pipeline.yaml` on a `gpu-run/pipeline/<id>` branch. |
| `gpu.yml` (GPU queue) | a push of `gpu-run/<queue>/<id>`; on demand; pull requests touching `gpu/queue/**` (hosted, dry run) | Runs a queue (GPU or CPU) on the owner's self-hosted runner, commits to the `gpu-run` branch, opens the pull request to `main` (`docs/GPU_RUNNER.md`). |
| `gpu-switch.yml` (GPU switch) | on demand | Writes the soft-stop flag; switched on, restarts every pending `gpu-run` branch. |
| `model.yml` (Model) | pull requests and pushes touching PrettyView's paths; on demand | PrettyView and the SysML model (row above). |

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
  `absent` (grid positions with no cell: declared by `w:gridBefore`/`w:gridAfter`, or left by a
  row that ends early), `notes` (full-width TAN cells), `cells` (`row`, `col` 1-based top-left
  grid coordinates, `rowspan`, `colspan`, `header`, `paragraphs`, `text`), `parser`, `source`,
  `locator`. `paragraphs` is the canonical cell content, one entry per paragraph in order:
  `text` (runs through smart tags, content controls, simple fields, hyperlinks and insertions;
  deletions excluded; `w:br`/`w:cr` as `\n`, `w:tab` as `\t`, `w:noBreakHyphen` as U+2011,
  `w:softHyphen` as U+00AD, `w:sym` as its character), optional `style` (TAH, TAL, TAC, TAN…),
  `marks` (`[start, end, kind]`, kinds `bold`, `italic`, `sup`, `sub`, `strike`, `hidden`, from
  the run's direct formatting), `objects` (`at` an
  offset in `text`; kinds `symbol` with its font, `image` / `embedded` with a name, `equation`
  with its text, `footnote` / `endnote` with the note id); a nested table stands as
  `{"table": "table~k"}`. `text` is the cell's paragraphs joined by newlines (a nested table as
  `[table~k]`), kept for the lossy views.
  Markdown records have every cell 1x1, `spans_known: false`, and `continuation` when the
  first row is empty (the converter splits a table at page breaks).
- **Addresses and locators:** a cell is `<table address>/r<row>c<col>`. `source` is
  `{file, sha256}` of the parsed file (the member of the 3GPP zip or the mirror file; the
  document's `origin` in `source.json` says where it came from). A clause `locator` is
  `{block, blocks: [first, last], bookmarks}`: body blocks (paragraphs and tables counted
  together) from its heading to the block before the next heading, and the heading's Word
  bookmarks. A table `locator` is `{block, table_index, caption_block, clause}`;
  `table_index` counts every `w:tbl` of the document in order, nested ones included, so
  (sha256, table_index, row, col) reads a cell back (`specdoc.read_cells`). The Markdown path
  uses `{line, lines}` and `{lines, caption_line}` (1-based lines of `raw.md`). A future viewer
  can render one spec@version to HTML with an anchor per clause, table and cell from these.
- **Views of a table:** the JSON record is canonical. `to_html` is the one lossless reading
  form: `<table id>` with the record's other fields in `data-record`, `<caption>`, one `<tr>`
  per grid row, `<th>`/`<td>` with `rowspan`/`colspan` and `id` = cell address, a `<p>` per
  paragraph (class = style), `<br>`, `<b>`/`<i>`/`<sup>`/`<sub>`/`<s>`/`<span class="hidden">`, objects as
  empty `<span class="object" data-object>`, nested tables in place; `from_html` gives back the
  identical records. `render` is the LOSSY compact retrieval view used in clause text (spans
  repeated, whitespace collapsed, marks and objects dropped): a bit layout as
  `<octet label>: bits 8–5: <field>; bit 4: …`, any other table as a pipe grid.
- **Table check:** `results/sources/nas_specs_table_check.json` holds per document the
  records by kind, bound captions, unbound Table captions, uncaptioned tables with their
  clause, duplicate labels, references and dangling ones, span and nesting counts, pass flags
  for `sources.nas_specs.table_check.rule`, and for documents in the mirror the table counts
  by clause where they differ. `_table_sample.jsonl` holds a few tables per type by eye.
- **Sources lock:** `sources.lock.json` beside `params.yaml` maps each source to
  `{path below data/<source>/raw: sha256}` for every file it downloads; `source.json` records
  the observed `sha256` of each download. A 3GPP archive that changes upstream shows as a
  failed fetch and then as a reviewed diff of this file.
- **Contents check:** `toc.jsonl` (`spec`, `version`, `level`, `number`, `title`) holds the
  entries of each `.docx`'s own table of contents (body paragraphs in style `toc n`);
  `results/sources/nas_specs_toc_check.json` compares them with the clauses both ways, per
  document, with the contents' depth, the clauses deeper than it, and the exceptions by category.
- **Census:** `results/e1_collision_census/metrics.json` holds, for clauses and tables under the
  masked and unmasked normalisation, H (share of in-scope units with a harmful near-identical
  partner) and the confusable and >= 0.80 shares by axis, H by depth and section, the diff-class
  mix, group sizes, exclusions, candidate recall, sensitivity and the verdict;
  `minimal_pairs.jsonl` lists every harmful pair (masked) by address only, the input of E2;
  `pairs_sample.jsonl` holds 40 pairs with up to 300 characters of context per side. Its
  `robustness` block bounds the classifier: near-identical denominators, stricter classifiers
  (numeric/modal, strict identifiers, aligned substitution), an editorial filter, template groups
  removed, single-release corpora, unique passages and renumbered versus sibling moves;
  `minimal_pairs.jsonl` marks aligned substitutions `minimal: true`; `review_sample.csv` holds 100
  pairs with empty label columns for people to fill.
  `notebooks/e1_census.py` displays them; it computes no reported number.
- **Table fidelity:** `results/sources/nas_specs_table_fidelity.json`
  (`experiments/p3_table_fidelity.yaml`) holds per .docx-parsed document every table read from
  the XML by `source_cells` / `source_inventory` and compared with its record: inventory counts
  source vs stored, the exact share of the grid-and-text round trip and of the HTML round trip,
  mismatching table addresses by category, and the categories of tables without header rows.
  `results/sources/nas_specs_table_eval.json` is the record of the retrieval experiment p2
  (no stage writes it any more; its code is in git history).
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
| A pipeline step | Add an `ir` subcommand to `COMMANDS` and a stage in `dvc.yaml` listing every module the handler uses (`tests/unit/test_dvc_deps.py` checks it) | Add a file under `scripts/` |
| A downloaded file or a changed upstream file | Fetch it, review the failure's observed sha256, run `ir lock-hashes <source>` and commit `sources.lock.json` | Edit hashes by hand or skip the check |
| An analysis or figure | Add a marimo notebook that reads `results/` | Compute reported numbers in a notebook |
| A figure of the model | Declare a `view` in `docs/model/Views.sysml` (its `expose`, `filter` and view kind decide what is drawn), render it as CI does (`.github/workflows/model.yml`: `--preset screen` for `<view>.svg`, `--preset double --suffix .paper` and `--theme mono --suffix .mono` for the paper figures), and commit the three SVGs. Presentation options for paper only (`collapse`, `param_types`, `compartments`, `short_names`, `layout`) go under `"paper"` in `docs/model/prettyview.json`. For a PDF: `rsvg-convert -f pdf view.svg -o view.pdf` (CI writes these to its artifact) | Draw or edit a figure by hand, or add a layout file |
| A drawing convention for metadata | Add a mapping to `docs/model/prettyview.json` | Write it into PrettyView |
| A configuration value shown in a figure | Add it to `docs/model/gen_config.py`, run it, and redefine an attribute of the model with a reference to the generated value | Copy a number from `params.yaml` into a `.sysml` file |
| A colour, line width or font | `theme_overrides` in `docs/model/prettyview.json`, or a theme file (`"theme": "file.json"`, which may `extends` a built-in theme) | Colours in PrettyView's drawing code |
| A module, stage, store or source | Nothing in `docs/model/`: the research track does not edit the model. The PrettyView agent syncs the model to `main` (on the `prettyview` branch) and records in `docs/model/SYNC.md` the commit of `main` it reflects | Edit `docs/model/`, `prettyview/` or `.github/workflows/model.yml` in a research pull request |

## Rules

- One implementation per job. Before writing a helper, search `src/info_retrieval/` for it.
- No module without a caller in `cli.py`. No function without a test.
- Stage commands print a few lines; details go to files.
- Relevance labels are never written by a language model.
