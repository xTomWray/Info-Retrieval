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
    item def <'D1'> LockRecord {
        doc /* dvc.lock: md5 of every dependency and output of every stage. */
        @Storage { store = Store::git; }
    }

    // ---- The stages (dvc.yaml) ----------------------------------------------------------------

    action def Fetch {
        @Implementation { file = "src/info_retrieval/cli.py"; function = "cmd_fetch"; }
        in item spec : SourceSpec;
        in item files : SourceFile [1..*];
        out item collection : Collection;
        out item record : SourceRecord;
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

    action def <'F1'> RunExperiment {
        doc /* manifest@<id>, retrieve@<id> and evaluate@<id>: once per key under `runs`. */
        in item params : RunParameters;
        in item collection : Collection;
        out item manifestFile : DataManifest;
        out item run : TrecRun;
        out item runMetadata : RunMetadata;
        out item metrics : Metrics;
        out item perQuery : PerQueryScores;

        action <'A2'> manifest : BuildManifest;
        // The values are those of the working baseline run (Config.sysml, from params.yaml).
        action <'A3'> retrieve : Retrieve {
            attribute :>> fields = InfoRetrievalConfig::baselineFields;
            attribute :>> stemmer = InfoRetrievalConfig::baselineStemmer;
            attribute :>> method = InfoRetrievalConfig::baselineMethod;
            attribute :>> k1 = InfoRetrievalConfig::baselineK1;
            attribute :>> b = InfoRetrievalConfig::baselineB;
            attribute :>> k = InfoRetrievalConfig::baselineK;
        }
        action <'A4'> evaluate : Evaluate {
            attribute :>> measures = InfoRetrievalConfig::baselineMeasures;
        }

        bind manifest.collection = collection;
        bind retrieve.params = params;
        bind retrieve.collection = collection;
        bind evaluate.collection = collection;
        flow retrieve.run to evaluate.run;
        first retrieve then evaluate;

        bind manifestFile = manifest.manifest;
        bind run = retrieve.run;
        bind runMetadata = retrieve.runMetadata;
        bind metrics = evaluate.metrics;
        bind perQuery = evaluate.perQuery;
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

        flow fetch.collection to checkParse.ours;
        flow fetch.collection to checkParse.theirs;
        flow fetch.collection to checkTables.ours;
        flow fetch.collection to checkTables.mirrorTables;
        flow fetch.collection to runExperiment.collection;
        flow fetch.collection to census.clauses;
        flow runExperiment.metrics to status.metrics;
        flow fetch.record to status.sources;
        bind runExperiment.params = params;
        bind status.experiments = experiments;

        first fetch then checkParse;
        first fetch then checkTables;
        first fetch then runExperiment;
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
        doc /* github.com/xTomWray/Info-Retrieval: code, params, dvc.lock, small results. */
        item lock : LockRecord;
    }
    part def PrivateBucket {
        doc /* hf://buckets/xTomWray/IR-RAG-researchdata/dvc-cache: every DVC-tracked output by
             * content hash; the default DVC remote `hf`. Private: it holds 3GPP text. */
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
        connection reproduce connect runner to ir;
    }

    part <'SYS'> system : InfoRetrievalSystem;
}
