// The three conventions of this repository's diagrams, as SysML v2 metadata.
// Applied with `@Name { ... }` in the body of the element they describe.
package InfoRetrievalConventions {
    private import ScalarValues::*;

    enum def Store {
        doc /* Where a file is kept. Absent on elements that are not stored. */
        enum git;
        enum bucket;
    }

    metadata def Storage {
        attribute store : Store;
    }

    enum def StatusKind {
        doc /* What exists at the commit the model describes. An element with no Status
             * metadata exists on main; `inOpenPR` names the pull request it comes from;
             * `planned` has no code on any branch. */
        enum exists;
        enum inOpenPR;
        enum planned;
    }

    metadata def Status {
        attribute kind : StatusKind;
        attribute pr : Integer [0..1];
    }

    metadata def Implementation {
        doc /* The file and, where there is one, the function that implements an element. */
        attribute file : String;
        attribute function : String [0..1];
    }
}
