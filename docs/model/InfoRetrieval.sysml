// The System view of the repository on main (the commit named in docs/model/SYNC.md).
// Short names (<'A3'>) are the stable ids of the hand-drawn diagrams: an action or part keeps
// its id on the usage the diagram draws, an item on its definition.
package InfoRetrieval {
    private import InfoRetrievalConventions::*;
    private import ScalarValues::*;

    // ---- What flows -------------------------------------------------------------------------

    item def <'I0'> RunParameters {
        doc /* params.yaml: `sources` (datasets, specification versions, mirror files, check
             * rules) and `runs` (data, k, fields, bm25, measures). */
        @Storage { store = Store::git; }
    }
    item def SourceSpec :> RunParameters {
        doc /* One entry under `sources`: kind huggingface or tgpp. */
    }
    item def <'I9'> ExperimentRecord {
        doc /* experiments/<id>.yaml: hypothesis, decision rule, status, grid, outcome. */
        @Storage { store = Store::git; }
    }
    item def SourceFile {
        doc /* What a source delivers: a 3GPP zip per version, parquet files, the mirror's
             * raw.md or original .docx. */
    }
    item def <'C9'> Clause {
        doc /* One heading and the body under it; _id is <spec>@<version>#<clause>. */
        @Storage { store = Store::bucket; }
    }
    item def <'I12'> TableRecord {
        doc /* Lossless table record in tables.jsonl beside corpus.jsonl. */
        @Storage { store = Store::bucket; }
    }
    item def <'I1'> Collection {
        doc /* data/<source>/: corpus.jsonl (clauses or passages), tables.jsonl, queries.jsonl,
             * qrels*.tsv, raw/ and source.json; which files depends on the source. */
        @Storage { store = Store::bucket; }
        item clauses : Clause [0..*];
        item tables : TableRecord [0..*];
    }
    item def <'I2'> SourceRecord {
        doc /* results/sources/<source>.json: counts, resolved commit, per-document origin and
             * audit, manifest sha256. */
        @Storage { store = Store::git; }
    }
    item def <'I10'> ParseCheckReport {
        doc /* results/sources/gsma_3gpp_parse_check.json and _parse_sample.jsonl. */
        @Storage { store = Store::git; }
    }
    item def <'I11'> TableCheckReport {
        doc /* results/sources/nas_specs_table_check.json, _table_sample.jsonl and
             * _table_fidelity.json. */
        @Storage { store = Store::git; }
    }
    item def <'I3'> DataManifest {
        doc /* results/<id>/manifest.json: sha256 and size of every collection file. */
        @Storage { store = Store::git; }
    }
    item def <'I4'> TrecRun {
        doc /* results/<id>/run.trec: qid Q0 docid rank score tag, ties broken by docid. */
        @Storage { store = Store::bucket; }
    }
    item def <'I5'> RunMetadata {
        doc /* results/<id>/metadata.yaml after the ir_metadata (PRIMAD) layout. */
        @Storage { store = Store::git; }
    }
    item def <'I6'> Metrics {
        doc /* results/<id>/metrics.json: {split: {measure: value}}. */
        @Storage { store = Store::git; }
    }
    item def <'I7'> PerQueryScores {
        doc /* results/<id>/per_query.jsonl. */
        @Storage { store = Store::bucket; }
    }
    item def SpecDocument {
        doc /* One specification version as .docx: a member of its archive zip, or the GSMA/3GPP
             * mirror's original .docx (its raw.md only where no .docx exists). */
    }
    item def SourcesLock {
        doc /* sources.lock.json: the sha256 of every downloaded file, per source; a download
             * that differs fails fetch. Recorded deliberately with ir lock-hashes. */
        @Storage { store = Store::git; }
    }
    item def TocCheckReport {
        doc /* results/sources/nas_specs_toc_check.json: clauses against each document's
             * table of contents, both ways. */
        @Storage { store = Store::git; }
    }
    item def Environment {
        doc /* uv.lock: the exact Python environment, installed with uv sync --locked. */
        @Storage { store = Store::git; }
    }
    item def <'D1'> LockRecord {
        doc /* dvc.lock: md5 of every dependency and output of every stage. */
        @Storage { store = Store::git; }
    }

    // ---- The stages (dvc.yaml) ----------------------------------------------------------------

    action def Fetch {
        doc /* ir fetch <source>: sources.fetch, one stage fetch@<source> per source. Every
             * download is checked against sources.lock.json; a mismatch fails the stage. */
        @Implementation { file = "src/info_retrieval/cli.py"; function = "cmd_fetch"; }
        in item spec : SourceSpec;
        in item files : SourceFile [1..*];
        in item lock : SourcesLock;
        out item collection : Collection;
        out item record : SourceRecord;
        attribute fromHuggingface : Boolean;  // spec.kind == "huggingface"
        attribute zipHasDocx : Boolean;  // the version's zip has a .docx member

        first start;
        then decide byKind;
            if fromHuggingface then huggingface;
            else tgpp;
        action huggingface {
            doc /* _fetch_huggingface: telco_dpr and gsma_3gpp, at a pinned revision. */
            action <'G4'> resolveCommit {
                doc /* resolve_commit: the hub API maps the revision to a commit sha. */
            }
            action <'G7'> download {
                doc /* download: each listed file at that commit (_get, with a descriptive
                     * User-Agent), under raw/. */
                out item raw : SourceFile [1..*];
            }
            action <'G9'> convert {
                doc /* CONVERTERS[converter]: convert_telco_dpr (corpus, queries, qrels per
                     * split) or convert_gsma_3gpp (parse_markdown). */
                in item raw : SourceFile [1..*];
            }
            first resolveCommit then download;
            first download then convert;
            flow download.raw to convert.raw;
        }
        action tgpp {
            doc /* _fetch_tgpp: nas_specs, one archive zip per specification version. */
            action <'G26'> mirror {
                doc /* download: the GSMA/3GPP mirror files listed under mirror.files, first. */
                out item docx : SpecDocument [0..*];
            }
            action <'G8'> getZip {
                doc /* tgpp_url and _get: the version's zip, kept under raw/; its .docx
                     * members, sorted. */
                out item docx : SpecDocument [0..*];
            }
            action <'G11'> parseZip {
                doc /* specdoc.parse and specdoc.audit of each .docx member (Segmentation). */
                in item docx : SpecDocument;
            }
            action parseMirror {
                doc /* the mirror file listed for that version, parsed the same way. */
                in item docx : SpecDocument;
            }
            action <'G17b'> writeCorpus {
                doc /* corpus.jsonl and tables.jsonl under data/nas_specs/. */
            }
            first mirror then getZip;
            first getZip then members;
            decide members;
                if zipHasDocx then parseZip;
                else parseMirror;
            first parseZip then parsed;
            first parseMirror then parsed;
            merge parsed;
            then writeCorpus;
            flow getZip.docx to parseZip.docx;
            flow mirror.docx to parseMirror.docx;
        }
        action <'G18'> writeRecord {
            doc /* source.json with the counts; ir fetch adds the manifest sha256 of
                 * data/<source> and writes results/sources/<source>.json. */
            out item record : SourceRecord;
        }
        first huggingface then fetched;
        first tgpp then fetched;
        merge fetched;
        then writeRecord;
        first writeRecord then done;
        bind record = writeRecord.record;
    }
    action def CheckParse {
        attribute minMatchedShare : Real;
        attribute minWithinBandShare : Real;
        attribute ratioBand : String;
        @Implementation { file = "src/info_retrieval/cli.py"; function = "cmd_check_parse"; }
        in item ours : Collection;
        in item theirs : Collection;
        out item report : ParseCheckReport;
    }
    action def CheckTables {
        @Implementation { file = "src/info_retrieval/cli.py"; function = "cmd_check_tables"; }
        in item ours : Collection;
        in item mirrorTables : Collection;
        out item report : TableCheckReport;
    }
    action def BuildManifest {
        @Implementation { file = "src/info_retrieval/cli.py"; function = "cmd_manifest"; }
        in item collection : Collection;
        out item manifest : DataManifest;
    }
    action def Retrieve {
        @Implementation { file = "src/info_retrieval/cli.py"; function = "cmd_retrieve"; }
        attribute fields : String;
        attribute stemmer : String;
        attribute method : String;
        attribute k1 : Real;
        attribute b : Real;
        attribute k : Integer;
        in item params : RunParameters;
        in item collection : Collection;
        in item manifest : DataManifest;  // checked against the collection before retrieving
        out item run : TrecRun;
        out item runMetadata : RunMetadata;
    }
    action def Evaluate {
        @Implementation { file = "src/info_retrieval/cli.py"; function = "cmd_evaluate"; }
        attribute measures : String;
        in item run : TrecRun;
        in item collection : Collection;
        out item metrics : Metrics;
        out item perQuery : PerQueryScores;
    }
    action def ReportStatus {
        @Implementation { file = "src/info_retrieval/cli.py"; function = "cmd_status"; }
        in item metrics : Metrics [0..*];
        in item experiments : ExperimentRecord [0..*];
        in item sources : SourceRecord [0..*];
    }
    action def Census {
        doc /* Experiment e1_collision_census: blocked by exactly this stage. */
        @Status { kind = StatusKind::planned; }
        in item clauses : Collection;
    }

    action def CheckTableFidelity {
        doc /* experiments/p3_table_fidelity.yaml: every table of each .docx-parsed
             * document read again from the XML and compared with its stored record. */
        @Implementation { file = "src/info_retrieval/cli.py"; function = "_fidelity"; }
        in item docx : SpecDocument;
        in item tables : TableRecord [0..*];
        out item report : TableCheckReport;
        action readXml {
            doc /* specdoc.table_elements; tables.source_cells and source_inventory: the
                 * XML read without the parser. */
        }
        then fork compare;
            then roundTrip;
            then inventory;
            then htmlRoundTrip;
        action roundTrip {
            doc /* tables.round_trip: grid and paragraph texts of every cell. */
        }
        action inventory {
            doc /* source_inventory against stored_inventory: marks, symbols, objects,
                 * nested tables. */
        }
        action htmlRoundTrip {
            doc /* from_html(to_html(record)) == record: the reading form is lossless. */
        }
        first roundTrip then compared;
        first inventory then compared;
        first htmlRoundTrip then compared;
        join compared;
        then writeReport;
        action writeReport {
            doc /* results/sources/nas_specs_table_fidelity.json, with the reasons tables
                 * have no header row. */
            out item report : TableCheckReport;
        }
        bind report = writeReport.report;
    }

    action def Segment {
        doc /* One specification version: specdoc.parse into clause and table records (in
             * fetch@nas_specs), then the table fidelity check (in check_tables). The unit of
             * retrieval is the clause: one heading and the body directly under it. */
        in item docx : SpecDocument;
        out item clauses : Clause [0..*];
        out item tables : TableRecord [0..*];
        out item report : TableCheckReport;
        attribute isTable : Boolean;  // a w:tbl block
        attribute isBoundCaption : Boolean;  // a Table/Figure caption bound to a table
        attribute isHeading : Boolean;  // a Heading n or Hn style, with text
        attribute moreBlocks : Boolean;

        first start;
        then parse;
        action <'C1'> parse {
            doc /* specdoc.parse: python-docx; the body's w:p and w:tbl blocks in document
                 * order feed one _Builder, which the Markdown parser shares. */
            @Implementation { file = "src/info_retrieval/specdoc.py"; function = "parse"; }
            in item docx : SpecDocument;
            out item clauses : Clause [0..*];
            out item tables : TableRecord [0..*];
            action <'C2'> nextBlock {
                doc /* the next block; captions were bound to tables by position first
                     * (tables.bind). */
            }
            then decide blockKind;
                if isTable then tableRecord;
                if isBoundCaption then nextBlock;
                if isHeading then heading;
                else paragraph;
            action <'C3'> tableRecord {
                doc /* tables.from_docx: the lossless record (grid with spans, each cell's
                     * paragraphs with marks, nested tables as child records); the clause text
                     * gets tables.render, a compact lossy form. */
                out item record : TableRecord [1..*];
            }
            action <'C4'> heading {
                doc /* _split_heading; a repeated number becomes n~2; _path: a new clause. */
            }
            action <'C5'> paragraph {
                doc /* the stripped text, appended to the current clause's body. */
            }
            first tableRecord then blockDone;
            first heading then blockDone;
            first paragraph then blockDone;
            merge blockDone;
            then decide more;
                if moreBlocks then nextBlock;
                else joinBodies;
            action <'C10'> joinBodies {
                doc /* _Builder.done: text = the body joined by newlines; block ranges. */
                out item clauses : Clause [0..*];
            }
            bind clauses = joinBodies.clauses;
            bind tables = tableRecord.record;
        }
        then fidelity;
        action <'C25'> fidelity : CheckTableFidelity;
        then done;
        bind parse.docx = docx;
        bind fidelity.docx = docx;
        flow parse.tables to fidelity.tables;
        bind clauses = parse.clauses;
        bind tables = parse.tables;
        bind report = fidelity.report;
    }

    action def <'F1'> RunExperiment {
        doc /* manifest@<id>, retrieve@<id> and evaluate@<id>: once per key under `runs`. */
        in item params : RunParameters;
        in item collection : Collection;
        out item manifestFile : DataManifest;
        out item run : TrecRun;
        out item runMetadata : RunMetadata;
        out item metrics : Metrics;
        out item perQuery : PerQueryScores;
        attribute moreSplits : Boolean;  // another qrels*.tsv

        action <'A2'> manifest : BuildManifest;
        // The values are those of the working baseline run (Config.sysml, from params.yaml).
        action <'A3'> retrieve : Retrieve {
            attribute :>> fields = InfoRetrievalConfig::baselineFields;
            attribute :>> stemmer = InfoRetrievalConfig::baselineStemmer;
            attribute :>> method = InfoRetrievalConfig::baselineMethod;
            attribute :>> k1 = InfoRetrievalConfig::baselineK1;
            attribute :>> b = InfoRetrievalConfig::baselineB;
            attribute :>> k = InfoRetrievalConfig::baselineK;
            action <'R7'> read {
                doc /* collection.read_jsonl_texts: corpus fields (non-empty, joined by a
                     * newline) and query text. */
            }
            action <'R9'> index {
                doc /* bm25s.tokenize (stop words, Snowball stemmer); BM25(k1, b, method). */
            }
            action <'R10'> search {
                doc /* the top k + TIE_MARGIN (100) documents per query. */
            }
            action <'R11'> cut {
                doc /* sort by (-score, doc_id) and keep k: ties are broken by document id,
                     * not by the library. */
            }
            action <'R12'> writeRun {
                doc /* collection.write_run: results/<id>/run.trec. */
            }
            action <'R14'> record {
                doc /* provenance.collect: platform, commit, method, data, manifest and params
                     * sha256, written to results/<id>/metadata.yaml. */
            }
            first read then index;
            first index then search;
            first search then cut;
            first cut then writeRun;
            first writeRun then record;
        }
        action <'A4'> evaluate : Evaluate {
            attribute :>> measures = InfoRetrievalConfig::baselineMeasures;
            action readRun {
                doc /* collection.read_run: results/<id>/run.trec. */
            }
            action <'R17'> nextSplit {
                doc /* the next qrels*.tsv: qrels.tsv is test, qrels_<s>.tsv is <s>. */
            }
            action <'R18'> score {
                doc /* evaluate: ir_measures calc_aggregate and iter_calc (trec_eval); the
                     * per-query rows go to per_query.jsonl. */
            }
            action <'R19'> writeMetrics {
                doc /* results/<id>/metrics.json: {split: {measure: value}}. */
            }
            first readRun then nextSplit;
            first nextSplit then score;
            first score then splits;
            decide splits;
                if moreSplits then nextSplit;
                else writeMetrics;
        }

        bind manifest.collection = collection;
        bind retrieve.params = params;
        bind retrieve.collection = collection;
        bind evaluate.collection = collection;
        flow retrieve.run to evaluate.run;
        flow manifest.manifest to retrieve.manifest;
        first retrieve then evaluate;

        bind manifestFile = manifest.manifest;
        bind run = retrieve.run;
        bind runMetadata = retrieve.runMetadata;
        bind metrics = evaluate.metrics;
        bind perQuery = evaluate.perQuery;
    }

    action def CheckToc {
        doc /* ir check-toc nas_specs (experiments/p4_hardening.yaml). */
        @Implementation { file = "src/info_retrieval/cli.py"; function = "cmd_check_toc"; }
        in item clauses : Collection;
        out item report : TocCheckReport;
    }

    action def StageGraph {
        doc /* dvc.yaml: what `dvc repro` runs, in the order its dependencies impose. */
        in item params : RunParameters;
        in item experiments : ExperimentRecord [0..*];

        action <'A1'> fetch : Fetch [3];
        action <'A6'> checkParse : CheckParse {
            attribute :>> minMatchedShare = InfoRetrievalConfig::parseMinMatchedShare;
            attribute :>> minWithinBandShare = InfoRetrievalConfig::parseMinWithinBandShare;
            attribute :>> ratioBand = InfoRetrievalConfig::parseRatioBand;
        }
        action <'A8'> checkTables : CheckTables;
        action runExperiment : RunExperiment [1..*];
        action <'A5'> status : ReportStatus;
        action <'A7'> census : Census;
        action checkToc : CheckToc;

        flow fetch.collection to checkParse.ours;
        flow fetch.collection to checkParse.theirs;
        flow fetch.collection to checkTables.ours;
        flow fetch.collection to checkTables.mirrorTables;
        flow fetch.collection to runExperiment.collection;
        flow fetch.collection to census.clauses;
        flow fetch.collection to checkToc.clauses;
        flow runExperiment.metrics to status.metrics;
        flow fetch.record to status.sources;
        bind runExperiment.params = params;
        bind status.experiments = experiments;

        first fetch then checkParse;
        first fetch then checkTables;
        first fetch then runExperiment;
        first fetch then checkToc;
        first runExperiment then status;
    }

    // ---- What exists and where ----------------------------------------------------------------

    part def ExternalSource {
        doc /* A pinned source outside the repository, reached with a descriptive User-Agent. */
        attribute revision : String [0..1];
        attribute releases : String [0..1];
        attribute specVersions : Integer [0..1];
        out item files : SourceFile [1..*];
    }
    part def CodeModule {
        doc /* One module of src/info_retrieval/. */
    }
    part def Cli {
        doc /* The `ir` command: one subcommand per stage, plus status. */
        @Implementation { file = "src/info_retrieval/cli.py"; function = "main"; }
        part <'P2'> sources : CodeModule {
            @Implementation { file = "src/info_retrieval/sources.py"; function = "fetch"; }
        }
        part <'P3'> specdoc : CodeModule {
            @Implementation { file = "src/info_retrieval/specdoc.py"; function = "parse"; }
        }
        part <'P9'> tables : CodeModule {
            @Implementation { file = "src/info_retrieval/tables.py"; function = "from_docx"; }
        }
        part <'P4'> hashing : CodeModule {
            @Implementation { file = "src/info_retrieval/hashing.py"; function = "build_manifest"; }
        }
        part <'P5'> collection : CodeModule {
            @Implementation { file = "src/info_retrieval/collection.py"; function = "read_jsonl_texts"; }
        }
        part <'P6'> bm25 : CodeModule {
            @Implementation { file = "src/info_retrieval/bm25.py"; function = "retrieve"; }
        }
        part <'P7'> provenance : CodeModule {
            @Implementation { file = "src/info_retrieval/provenance.py"; function = "collect"; }
        }
        part <'P8'> scoring : CodeModule {
            @Implementation { file = "src/info_retrieval/evaluate.py"; function = "evaluate"; }
        }
        perform action pipeline : StageGraph;
    }
    part def GitRepository {
        doc /* github.com/xTomWray/Info-Retrieval: code, params, dvc.lock, small results. A
             * result is a commit with its dvc.lock and results/. */
        item <'D7'> params : RunParameters;
        item <'D6'> environment : Environment;
        item sourcesLock : SourcesLock;
        item <'D1'> lock : LockRecord;
        item <'D4'> sourceRecords : SourceRecord [0..*];
        item <'D3'> manifests : DataManifest [0..*];
        item <'D2'> runMetadata : RunMetadata [0..*];
        item <'D8'> metrics : Metrics [0..*];
    }
    part def PrivateBucket {
        doc /* hf://buckets/xTomWray/IR-RAG-researchdata/dvc-cache: every DVC-tracked output by
             * content hash; the default DVC remote `hf`. Private: it holds 3GPP text. */
        item <'B1'> collections : Collection [0..*];
        item <'B2'> runs : TrecRun [0..*];
        item <'B3'> perQuery : PerQueryScores [0..*];
    }
    part def CIRunner {
        doc /* .github/workflows/experiments.yml: dvc pull, dvc repro, ir status, commit the
             * record, hf sync, dvc status --cloud, upload the artifact. */
        @Implementation { file = ".github/workflows/experiments.yml"; function = "repro"; }
    }

    part def InfoRetrievalSystem {
        part <'X1'> tgppArchive : ExternalSource {
            doc /* https://www.3gpp.org/ftp/Specs/archive: one zip per specification version. */
            attribute :>> releases = InfoRetrievalConfig::tgppReleases;
            attribute :>> specVersions = InfoRetrievalConfig::tgppSpecVersions;
        }
        part <'X2'> telcoDpr : ExternalSource {
            doc /* Hugging Face dataset thainasaraiva/Telco-DPR at a pinned commit. */
            attribute :>> revision = InfoRetrievalConfig::telcoDprRevision;
        }
        part <'X3'> gsmaMirror : ExternalSource {
            doc /* Hugging Face dataset GSMA/3GPP at a pinned revision: raw.md and original .docx. */
            attribute :>> revision = InfoRetrievalConfig::gsmaRevision;
        }
        part <'P1'> ir : Cli;
        part <'S1'> repo : GitRepository {
            @Storage { store = Store::git; }
        }
        part <'S2'> bucket : PrivateBucket {
            @Storage { store = Store::bucket; }
        }
        part <'S3'> runner : CIRunner;

        connection archiveDownload connect tgppArchive to ir.sources;
        connection datasetDownload connect telcoDpr to ir.sources;
        connection mirrorDownload connect gsmaMirror to ir.sources;
        connection checkout connect repo to runner;
        connection commitRecord connect runner to repo;
        connection pull connect bucket to runner;
        connection sync connect runner to bucket;
        connection cloudStatus connect runner to bucket;  // dvc status --cloud
        connection reproduce connect runner to ir;
    }

    part <'SYS'> system : InfoRetrievalSystem;
}
