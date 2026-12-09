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
}
