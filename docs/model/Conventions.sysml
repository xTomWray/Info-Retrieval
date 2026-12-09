// The three conventions of this repository's diagrams, as SysML v2 metadata.
// Applied with `@Name { ... }` in the body of the element they describe.
package InfoRetrievalConventions {
    private import ScalarValues::*;

    doc /* Where a file is kept. Absent on elements that are not stored. */
    enum def Store {
        enum git;
        enum bucket;
    }

    metadata def Storage {
        attribute store : Store;
    }

    doc /* What exists at the commit the model describes. An element with no Status metadata
         * exists on main; `inOpenPR` names the pull request it comes from; `planned` has no
         * code on any branch. */
    enum def StatusKind {
        enum exists;
        enum inOpenPR;
        enum planned;
    }

    metadata def Status {
        attribute kind : StatusKind;
        attribute pr : Integer [0..1];
    }

    doc /* The file and, where there is one, the function that implements an element. */
    metadata def Implementation {
        attribute file : String;
        attribute function : String [0..1];
    }
}
