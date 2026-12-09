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
