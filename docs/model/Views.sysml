// The declared views of the model. Each is typed by a standard view definition
// (SysML v2 StandardViewDefinitions), so a tool that reads the type knows the diagram kind.
package InfoRetrievalViews {
    private import StandardViewDefinitions::*;
    private import Views::*;

    view <'V1'> systemStructure : GeneralView {
        doc /* The parts of the system and the code modules of the `ir` command. */
        expose InfoRetrieval::InfoRetrievalSystem::**;
        expose InfoRetrieval::Cli::**;
        filter @SysML::PartUsage or @SysML::PartDefinition;
    }

    view <'V2'> systemInterconnection : InterconnectionView {
        doc /* Who connects to whom: sources, the `ir` command, the repository, the bucket and
             * the CI runner. */
        expose InfoRetrieval::InfoRetrievalSystem::**;
        render asInterconnectionDiagram;
    }

    view <'V3'> runExperimentFlow : ActionFlowView {
        doc /* The per-run chain: manifest, retrieve, evaluate and what flows between them. */
        expose InfoRetrieval::RunExperiment;
    }

    view <'V4'> ingest : ActionFlowView {
        doc /* ir fetch <source>: the Hugging Face and the 3GPP paths, and the source record. */
        expose InfoRetrieval::Fetch::**;
    }

    view <'V5'> segmentation : ActionFlowView {
        doc /* From a specification version to clause and table records. */
        expose InfoRetrieval::Segment::**;
    }

    view <'V8'> tableFidelity : ActionFlowView {
        doc /* The table fidelity check: each stored table record against the XML it came from. */
        expose InfoRetrieval::CheckTableFidelity::**;
    }

    view <'V6'> retrievalEvaluation : ActionFlowView {
        doc /* One run: what retrieve and evaluate do inside. */
        expose InfoRetrieval::RunExperiment::**;
    }

    view <'V7'> reproducibility : InterconnectionView {
        doc /* What the repository and the bucket hold, and how the CI runner moves it: a result
             * is a commit with its dvc.lock and results/. */
        expose InfoRetrieval::InfoRetrievalSystem::repo;
        expose InfoRetrieval::InfoRetrievalSystem::runner;
        expose InfoRetrieval::InfoRetrievalSystem::bucket;
        render asInterconnectionDiagram;
    }
}
