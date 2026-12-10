# Validation record

Written by hand from the logs of the `Model` workflow (`.github/workflows/model.yml`) on pull
request #10. The workflow also keeps each tool's version and full output as the artifact
`sysml-model-<sha>`.

## Tools (pinned)

| Tool | Version | Installed by | Time on the runner |
|---|---|---|---|
| SysML2Tools (MIT) | 0.3.0+c809eefcec7121fc225ab5d98a41a0e31f966705 | `actions/setup-dotnet` 10.0.x, then `dotnet tool install -g DemaConsulting.SysML2Tools.Tool --version 0.3.0` | 9–13 s (.NET 6–7 s, tool 3–6 s) |
| OpenSysML (Apache-2.0) | v0.13.0, commit df402e904b2d, built 2026-11-26 | release tarball `opensysml-linux-amd64.tar.gz`, sha256 checked against the release's `SHA256SUMS.txt` | 1 s |
| Graphviz (to lay out OpenSysML's DOT) | Ubuntu package | `apt-get install graphviz` | 6–16 s |

The whole job takes under a minute: run 48230542094 took 39 s, of which installing took 16 s, validating 5 s and rendering 11 s.

## The committed model

| Run | Commit | SysML2Tools `lint --strict-unresolved` | OpenSysML `-strict -validate` |
|---|---|---|---|
| 48229596044 | c6af2e0 | `lint: no errors found.` exit 0, no warnings | `no errors`, exit 0, 2 warnings |
| 48230542094 | 43814a7 | same | same |

OpenSysML's two warnings are about its executor, not about conformance:
`action-step-multiplicity-not-fixed` (`runExperiment : RunExperiment [1..*]`) and
`action-step-multiplicity-unsupported` (flows at the pins of `fetch : Fetch [3]`). The
multiplicities say what DVC does (one fetch per source, one run chain per key under `runs`), so
they are kept.

Run 48229596044 passed for the right reason, but its validation steps ran under `bash -e`
without `pipefail`, so `tool | tee` could not have failed the step. Every run step now uses
`shell: bash` (`-eo pipefail`); runs from 48229821056 on are gated.

## Deliberate errors (scratch copies made at run time, never committed)

Runs 48229821056 (first three) and 48230318164 (last two).

| Error | SysML2Tools | OpenSysML |
|---|---|---|
| Unresolved type (`manifest : BuildManifestX`) | caught: 3 errors (the type and the two features reached through it), exit 1 | caught: 3 errors, with a "did you mean BuildManifest?" hint, exit 2 |
| Flow between items of different types (`flow retrieve.run to evaluate.collection`, TrecRun into Collection) | not reported, exit 0 | not reported, exit 0 |
| Duplicate name in a package (`item def Metrics` twice) | not reported, exit 0 | caught: `name-conflict` at both declarations, exit 2 |
| Reserved keyword as a name (`out item metadata`) | caught: 4 syntax errors and a follow-on unresolved reference, exit 1 | caught: `reserved-keyword-name` at both declarations, exit 2 |
| Unresolved standard-library member (`import ScalarValues::Strin`) | caught, exit 1 | caught, exit 2 |

Where the tools disagree, or both are silent:

- **Duplicate name inside a package.** OpenSysML is right. KerML requires the memberships of a
  namespace to be distinguishable (the `validateNamespaceDistinguishibility` constraint of
  Namespace), and the OMG pilot implementation reports it as "Duplicate of other owned member
  name". SysML2Tools 0.3.0 checks duplicates only among root-level names (its user guide, "Duplicate
  Declarations"), and even those only as warnings.
- **Flow between mismatched item types.** Both tools accept it. OpenSysML's diagnostics reference
  says this is deliberate: ends of a flow typed by unrelated definitions "are not reported, since
  the specification states no such constraint". We did not confirm that against the specification
  text. If it holds, no conforming validator will catch this kind of mistake, and a check of our
  own would be needed.
- **`metadata` as a name.** Both reject it. `metadata` is a reserved keyword of the SysML v2
  textual notation. The model uses `runMetadata`, which is the standard-conforming form, so this
  is not a case of bending the model to a tool.

## Renderings (runs 48230045713, 48230318164)

Each tool rendered all three declared views without an error.

| View | SysML2Tools (SVG/PNG) | OpenSysML (Mermaid; DOT laid out by Graphviz) |
|---|---|---|
| `systemStructure` (general) | Legible. Shows every part with its short name and type (`<'P9'> tables : CodeModule`). Also draws each `connection` as an unlabelled line, so the tree is crossed by 8 extra lines. | Legible. Clean part tree with types; no short names. Without the view's `filter` it draws metadata usages, bindings and successions as nodes and becomes unreadable (11,000 px wide). |
| `systemInterconnection` | Good. Nested parts inside `ir : Cli`, docs as compartments, short names. Connections are drawn but not labelled with their names. | Mermaid: connections route to the edges of containers and are hard to follow. DOT: correct but very wide and small. No connection names. |
| `runExperimentFlow` (action flow) | Incomplete. Only `retrieve → evaluate` and start/done markers are drawn; `manifest`, the parameters and the item flow are missing. | Complete. Parameters, bindings, the item flow and the succession are all drawn, but cluttered; item types are not labelled. |

Neither tool shows the applied `@Storage`, `@Status` or `@Implementation` metadata in any
view, including OpenSysML with `-render-show all`. Neither draws stores as dashed or marks
pull-request work. None of the three renderings matches the hand-drawn System view for
reading.

## The export PrettyView reads

`sysml docs/model/*.sysml -convert api-json -library-references model.library.json -o
model.json` (OpenSysML v0.13.0) writes 1,494 elements in the API's JSON element form (the tool
calls it experimental). Checked against what a renderer needs:

| Needed | In the export |
|---|---|
| Element kinds, names, short names | `@type`, `declaredName`/`name`, `declaredShortName`/`shortName` |
| Nesting | `owner`, `ownedMember` (in declaration order), `ownedRelationship` |
| Typing | `FeatureTyping` relationships, and the derived `type` |
| Connections and their ends | `connectorEnd` → `ReferenceSubsetting` → the part, or a `chainingFeature` list for `ir.sources` |
| Flows with item types | `FlowUsage` with `sourceOutputFeature`/`targetInputFeature`, whose `type` is the item definition (`TrecRun`) |
| Successions | `SuccessionAsUsage` with `sourceFeature`/`targetFeature` |
| Parameters and directions | `direction` (`in`/`out`) on the parameters of each action def |
| `doc` text | `Documentation` with `body` and `documentedElement` |
| Metadata and values | `MetadataUsage` owned by the element, typed by our `metadata def`; each value a `FeatureValue` with a literal or a `FeatureReferenceExpression` to the enum literal |
| Views | `ViewUsage` with `MembershipExpose` (`isRecursive`), `ElementFilterMembership` (the filter as an `OperatorExpression` tree; `@` operands typed by `SysML::PartUsage` etc.), `ViewRenderingMembership` and the view definition it is typed by |

Library elements (`GeneralView`, `SysML::Systems::PartUsage`, `ScalarValues::String`) appear in
the export only as ids; their names are in the `-library-references` side file, which PrettyView
needs as well.

What the export does not carry: the validator's name and version, and a hash of the sources.
`python -m prettyview stamp` records both beside the export, and PrettyView refuses an export
whose bytes do not match its stamp. `sysx:sourceDocument` (the source path, as given on the command
line) appears only when several files are loaded, so the export is byte-identical only for the
same command run from the same directory. Two runs of the same command give identical bytes.

Reading the export showed a mistake in the model: the `doc` comments of `Conventions.sysml` were
written before each `enum def`/`metadata def` and so documented the package, not the definition.
They are now inside each definition.

Attribute values: a redefinition such as `attribute :>> k1 = InfoRetrievalConfig::baselineK1;`
is exported as an `AttributeUsage` with a `Redefinition` (its name and type are the derived
`name` and `type`) and a `FeatureValue` whose value is a `FeatureReferenceExpression` to the
attribute in `Config.sysml`; that attribute's own `FeatureValue` holds the literal. PrettyView
follows such a reference to the literal it stands for.

## PrettyView on public SysML v2 examples

Checked against `Systems-Modeling/SysML-v2-Release` (commit 15e8a46, "Updated for 2026-10"),
validated with OpenSysML v0.13.0 and exported as above. The examples declare no views, so a
small view file was written for each (outside this repository).

| Example | Views | Result |
|---|---|---|
| Camera (`Camera.sysml`, `PictureTaking.sysml`) | general, interconnection, action flow of `takePicture` | all pass `--check` |
| Flashlight | interconnection of `context`, action flow of `illuminateRegion`, general | all pass |
| Vehicle (`VehicleDefinitions`, `VehicleUsages`) | general of the definitions, interconnection of `vehicle_C1` | all pass |
| Simple Tests (`ControlNodeTest`, `DecisionTest`) | action flow of each | `DecisionTest` passes; `ControlNodeTest` fails `--check` with "not drawn: flow A2.a to F.a" (and two more) |

What the examples needed, now supported: an action usage as a view's root (`action takePicture
{ ... }` in a package), `succession flow` (drawn as an item flow), connections declared by a
nested part or by its definition, and general views wider than the page (layers wrap).

Not supported, and reported by `--check` as "not drawn" rather than drawn wrongly: a flow or
binding to a parameter of a fork, join, decision or merge node. Drawn but not yet in the
standard's notation: ports appear as small boxes inside their part rather than as squares on
its border. `SysML v2 Spec Annex A SimpleVehicleModel.sysml` and `Simple Tests/PartTest.sysml`
do not pass OpenSysML's validation, so they were not drawn.
