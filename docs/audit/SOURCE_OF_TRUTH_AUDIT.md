# Source of Truth Audit

## Current Representations Inventory

| Representation | Where it lives | Role |
|---|---|---|
| Raw IFC STEP text | Source file on disk | Canonical input for the cleanup pipeline |
| `IfcProcessor` in-memory model | `process_ifc.py` and consumers | Canonical mutable representation for processing and writing |
| Snapshot JSON | `ifc_backend.py` output and `.cache/ifc/*.json` | Derived structure cache for tree loading |
| `IfcStructureIndex` | `ifc_structure_index.py` | Derived navigational model for trees, details, and display |
| Host Qt selection state | `process_ifc_qt_app.py` and `viewer_panel_*_mixin.py` | Transient UI state |
| Native viewer selection state | `native_viewer_app.py` and JS scene state | Transient UI state |
| Excel workbook | `scripts/export_ifc_elements_to_xlsx.py` | Editable derived representation |
| Imported Excel row edits | `scripts/import_ifc_elements_from_xlsx.py` | User-supplied mutations to be re-applied to canonical IFC |
| Geometry chunk cache | `.cache/native_viewer_geometry` | Derived rendering cache |

## Current Source of Truth

### Explicit

- The IFC STEP source file is the upstream truth for cleanup and write-back.
- `IfcProcessor` is the authoritative in-memory model for mutation.
- `IfcStructureIndex` is authoritative only for derived tree, details, and display behavior.
- Excel rows are authoritative only for the user-intended edits they carry, not for the whole model.

### Implied

- `STEP ID` is the stable row identity for Excel round-trip.
- `GlobalId` is a read-only identity field and a display aid, not the import key.
- `localId` / `entity_id` is the runtime viewer identity in both viewers.
- Snapshot files are disposable and may be regenerated at any time.

## Concrete Identity Trace

For a single element:

1. STEP line is parsed by `IfcProcessor`.
2. `entity_id` becomes the local integer identity inside the processor.
3. `GlobalId` is read from the first IFC argument when present.
4. `ifc_backend.build_snapshot()` persists `globalId`, `name`, `description`, and hierarchy edges.
5. `IfcStructureIndex.from_snapshot()` rehydrates the tree and details model.
6. The host viewer uses the integer `entity_id` for tree and details interactions.
7. The native viewer also uses `localId`/`entity_id` for selection and properties IPC.
8. Excel export writes `STEP ID` plus `GlobalId`.
9. Excel import resolves rows by `STEP ID` and replays the edited values into `IfcProcessor`.

That trace is healthy in principle, but it only stays healthy if the derived layers never start inventing their own canonical identities.

## Synchronization Risks

| Risk | Current shape | Why it matters |
|---|---|---|
| Excel parser drift | Export script re-parses STEP independently | Export can disagree with canonical processing rules |
| Viewer drift | Legacy and native viewers maintain parallel selection/visibility logic | User-visible behavior can diverge during bug fixes |
| Snapshot drift | Cached JSON depends on helper formatting and schema version | Stale caches can misrepresent the current display policy |
| Identity confusion | `STEP ID`, `GlobalId`, `entity_id`, and `localId` all exist | It is easy to write the right value into the wrong place |
| Destructive cleanup drift | Cleanup steps can remove relations or rename entities | Data may disappear from downstream consumers without a clear audit trail |

## Data-Loss Risk Tables

### Input -> Transformation -> Output

| Input | Transformation | Output | Potentially lost data | Consequence | Proposed protection |
|---|---|---|---|---|---|
| STEP text | `IfcProcessor` cleanup steps | Output IFC | Non-target relations, project-specific naming nuance, unused groups | Over-aggressive cleanup changes downstream behavior | Add focused fixtures for destructive steps and keep intent explicit |
| STEP text | Excel export parser | Workbook | Type fidelity for values not modeled by the exporter | Round-trip mismatch or misleading workbook values | Add parity tests against `IfcProcessor` and document unsupported cases |
| Workbook edits | Excel import | Mutated IFC | Unsupported or mis-typed field semantics | Silent corruption if a field is accepted as text when it should be typed | Add type-aware import validation for booleans/numeric fields |
| Canonical IFC | Snapshot generation | JSON cache | Any field not copied into the snapshot schema | Stale or incomplete tree/details display | Keep snapshot schema small and versioned |

### High-Risk Fields

| Field / concept | Current treatment | Risk level | Recommended protection |
|---|---|---|---|
| `STEP ID` | Read-only, import key | Low | Preserve read-only status and round-trip tests |
| `GlobalId` | Exported/read-only | Low | Keep out of mutation paths unless explicitly supported |
| `Actual IFC Class` | Read-only export field | Low | Never write it from Excel import |
| Product fields | Mutated directly by index | Medium | Keep index mapping documented and tested |
| Pset scalar values | Display/export/import transformations vary | Medium | Add shared scalar unwrap and type-aware import handling |
| Structural relations | Some steps delete or rewrite them | High | Keep explicit audit tests and named cleanup policy |

## Recommended Canonical Model

The minimum viable canonical model is:

- `entity_id` as the runtime local identifier;
- `GlobalId` as the stable IFC identity when present;
- `STEP ID` as the Excel row key;
- `IfcProcessor` as the only write-capable model;
- `IfcStructureIndex` as a derived read model;
- snapshot JSON as a derived cache;
- Excel workbook as an editable transport format, not truth.

This preserves both IFC2x3 and IFC4 behavior because it does not require a schema migration. It only requires consistent identity mapping.

## Ownership Rules

1. `IfcProcessor` owns mutation.
2. `ifc_structure_index.py` owns display helpers and hierarchy reconstruction.
3. `ifc_backend.py` owns snapshot building and cache-keying.
4. Host UI modules own interaction state only.
5. Native viewer modules own subprocess UI state only.
6. Excel scripts own workbook serialization/deserialization only, not canonical identity policy.

## Update Rules

1. If a field changes the IFC file, it must flow through `IfcProcessor`.
2. If a field is for display only, it should be copied into the derived layer and kept read-only.
3. If a snapshot field changes shape, the snapshot schema must be bumped.
4. If an Excel column is editable, its import behavior must be type-aware and covered by tests.
5. If a viewer state is transient, it should not be promoted into a cache unless there is a clear reason.

## Migration Strategy

1. Keep all mutation paths anchored to `IfcProcessor`.
2. Move any shared display formatting into `ifc_structure_index.py`.
3. Add type-aware import validation for the Excel script, especially booleans and numerics.
4. Add shared regression tests for one concrete IFC element across STEP -> snapshot -> viewer -> Excel -> import -> STEP.
5. Only then consider shrinking the Excel script parser or the viewer-side derived state further.

## Required Regression Tests

- STEP ID round-trip through Excel export and import.
- GlobalId preserved through export/import and viewer display.
- Boolean property export/import round-trip, including invalid input rejection.
- Numeric quantity export/import round-trip with decimal and integer cases.
- Snapshot schema bump invalidates stale cache files.
- Native and legacy viewer selection behavior stays aligned for one assembly and one loose element.
- Destructive cleanup steps remove only the intended relations.

