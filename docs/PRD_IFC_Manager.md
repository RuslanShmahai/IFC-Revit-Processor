# PRD: REVIT-IFC Processor

## 1. Product positioning

REVIT-IFC Processor is a desktop BIM data cleanup tool for teams that export IFC from Revit and need a clean, readable, coordination-ready model before uploading it to Trimble Connect or using it in an openBIM review workflow.

Core positioning:

```text
Clean IFC. Reliable structure. Usable BIM data. Ready for coordination.
```

Historically the viewer was scoped as a validation-only workspace, not a generic IFC viewer. **This has changed (2026-07-09):** the product is now deliberately expanding the viewer into a full BIMVision-like navigation/selection/visibility surface with live IFC editing (attributes, Psets, spatial/assembly relationships), built on a native (IfcOpenShell-based) viewer process rather than the embedded That Open/Fragments JS viewer. Multi-IFC loading, BCF issue support and IDS validation are confirmed future scope (sequenced after the native viewer reaches navigation/selection/editing parity), not permanently excluded. See `docs/DECISIONS.md` for the decision record and `CLAUDE.md` for current agent-facing rules. The one-file cleanup pipeline (source IFC -> output IFC) remains the core, load-bearing workflow this expansion must not destabilize.

## 2. Problem

Revit IFC exports often contain data and structure issues that become visible only after the model is opened in a coordination platform.

Common issues:

- incorrect Project / Site / Building / Storey hierarchy;
- elements assigned to wrong storeys;
- elements outside useful spatial structure;
- excessive Revit-specific groups and relationships;
- noisy Psets and unnecessary parameters;
- missing or inconsistent `ObjectType`, `ProductName`, `Pset_Common` and Manufacturer Information;
- duplicate Revit assemblies;
- empty or invalid property values;
- manual IFC data editing is slow and risky without Excel;
- visual validation requires switching between tools.

The user needs a practical tool that cleans the IFC, exposes data for controlled editing, and lets the user validate the result before coordination starts.

## 3. Product goal

Create a stable desktop workflow for preparing one IFC file exported from Revit into a cleaner, more structured and more usable IFC deliverable.

The frozen MVP scope for this goal is defined in `docs/MVP_SCOPE.md`.

New features must not be added to MVP without an explicit product decision.

The MVP must focus on:

- predictable one-file processing;
- spatial structure cleanup;
- Pset and parameter visibility control;
- Excel export/import by stable identifiers;
- embedded viewer-based validation;
- Trimble Connect compatibility.

## 4. Non-goals for MVP

- Full replacement of Revit or authoring tools for model creation.
- Geometry/shape editing (moving, reshaping, or transforming 3D geometry). Attribute/Pset and structural-relationship editing (storey reassignment, assembly grouping) are IN scope - see §4.1.
- Full IFC schema coverage for every vendor-specific case.
- Cloud collaboration.
- Project history database.
- Batch processing of folders.
- Model comparison.
- Full multilingual UI.
- AI-based validation.

### 4.1 Confirmed future scope (no longer permanent non-goals)

The following were previously listed as non-goals/Later items and are now confirmed target scope, sequenced after the native viewer reaches navigation/selection/visibility + editing parity with the legacy embedded viewer (see `docs/DECISIONS.md` for the full decision record):

- Native (IfcOpenShell-based) 3D viewer as the primary/eventual sole viewer, replacing the embedded That Open/Fragments viewer.
- Live attribute/Pset editing and structural-relationship editing (reassign storey, group/regroup into assembly) directly from the viewer, written back to IFC via an explicit Save action.
- Multi-IFC session loading.
- BCF issue workflow.
- IDS (Information Delivery Specification) validation.

These are intentionally NOT scoped for the current MVP cycle - they follow the phased plan in `docs/DECISIONS.md`, starting with proving the native viewer can load and navigate a full real-world model (target validation case: a ~388 MB / ~3.6M-entity architectural export) before editing and multi-model features are layered on.

For current delivery work, treat `docs/MVP_SCOPE.md` as the authoritative MVP boundary and treat this PRD's future-scope notes as post-MVP unless the product owner explicitly changes the MVP definition.

## 5. Target users

### Primary ICP: BIM Coordinator

Works in a Revit-based team and prepares IFC models for Trimble Connect or another coordination environment.

Needs to:

- clean spatial structure;
- remove noise;
- check storey assignment;
- validate properties;
- reduce manual inspection time;
- avoid embarrassing model delivery issues.

### Secondary: BIM Manager / Rules Administrator

Defines project rules:

- which processing scenario to use;
- which Psets and parameters stay visible;
- which fields should be normalized;
- which validation warnings matter.

### Secondary: BIM Modeler / Engineer

Uses Excel export/import to correct values and return edited BIM data to IFC.

## 6. Primary model types

MVP focus:

- `KR` / structural models;
- `AR` / architectural models;
- `GP` / site/general plan models.

MEP profiles are later scope and should not drive MVP decisions.

## 7. Product principles

- The tool should solve practical IFC delivery problems, not become a heavy BIM platform.
- Every destructive or semi-destructive operation must be visible in a report.
- Excel import must be conservative and safe by default.
- Viewer features should support validation, not distract from cleanup.
- Roadmap items must not destabilize the core Revit IFC -> Trimble Connect workflow.

## 8. Feature matrix

| Area | Feature | Status | Priority | Notes |
|---|---|---:|---:|---|
| Core | 14-step IFC processing pipeline | Done | P0 | Keep order predictable. |
| Core | Source IFC / Output IFC file selection | Done | P0 | Source and output must not be identical. |
| Core | Scenario / script selection | Done | P0 | Scripts discovered in UI. |
| Core | Enable/disable individual processing steps | Done | P0 | Disabled steps must not run. |
| Core | Progress phases and log | Partial | P0 | Needs report consistency and traceback clarity. |
| Spatial | Reassign elements to correct storeys | Partial | P0 | Must support `Level` and `IfcSpatialContainer.Level`. |
| Spatial | Manual Project / Site / Building rename | Partial | P0 | Overrides must remain optional. |
| Psets | Pset visibility tree | Partial | P0 | Needs protected critical Psets. |
| Psets | Parameter-level visibility | Partial | P0 | Must support `Pset -> Parameter` structure. |
| Excel | Export IFC data to XLSX | Partial | P0 | Needs stable contract and editable column styling. |
| Excel | Import edited values from XLSX | Partial | P0 | Must match by `STEP ID`, never by row index. |
| Excel | Create missing Psets/parameters during import | Later | P2 | TODO/VERIFY against current importer behavior; keep v1 conservative unless the contract explicitly allows creation. |
| Viewer | Embedded That Open / Fragments viewer (legacy) | Done | P0 | Being superseded by the native viewer; kept as fallback during transition. |
| Viewer | Tree-viewer selection sync | Done | P0 | Preserve feedback-loop protections; must be ported to the native viewer, not reimplemented. |
| Viewer | BIMVision-like row vs checkbox behavior | Done | P0 | Active row and multi-selection basket stay separate. |
| Viewer | Properties panel with Psets | Done/Partial | P0 | Requires `IfcRelationsIndexer` (legacy) / `IfcStructureIndex` (native). |
| Viewer | Hide / Isolate / Show all / Transparent | Done | P0 | Implemented for both viewers - native viewer's `set_visibility` now acts on the 3D scene via per-type draw-groups (host-driven, no local buttons in the native window by design). |
| Viewer | Native viewer: full-model loading at scale | Done | P0 | Confirmed on the real ~388 MB / 24,292-element validation model - streaming geometry, correct orientation/scale. See `docs/DECISIONS.md` #14/#17. |
| Viewer | Native viewer: selection/visibility parity with legacy viewer | Done | P0 | Multi-id selection, real Hide/Isolate/Show All/Transparent, click-to-select (raycaster), tree checkboxes/Ctrl-Shift multi-select - reuses `ifc_visibility.py`'s renderer-agnostic id-expansion unchanged; echo-window and anchor-based multi-select were deliberately NOT ported (simpler mechanisms sufficient for the native tree's architecture). Confirmed stable on the real validation model after fixing a tree-selection regression, a checkbox-cascade hang, and an idle-state render flicker. See `docs/DECISIONS.md` #18. |
| Viewer | Native viewer: attribute/Pset live editing | Planned | P1 | Session-of-edits + explicit Save, reusing `IfcProcessor.modify()`/Excel-import patterns; must respect `EXCEL_CONTRACT.md` protected-field rules. |
| Viewer | Native viewer: structural editing (reassign storey, assembly grouping/regrouping) | Planned | P1 | Reuses `reassign_storeys()`/`create_assemblies()` mechanics from `process_ifc.py`. |
| Viewer | Native viewer becomes primary; legacy viewer retired | Planned | P2 | Only after native viewer reaches parity + editing is proven stable. |
| Viewer | Stronger 3D selection feedback | Planned | P2 | Outline/material highlight. |
| Viewer | Coloring by parameter with legend | Later | P2 | Needs stable selection/properties first. |
| Viewer | Multi-IFC session | Later | P2 | Confirmed future scope; sequenced after native viewer parity + editing (see §4.1). |
| Workflow | BCF integration | Later | P2 | Confirmed future scope; sequenced after native viewer parity + editing (see §4.1). |
| Validation | IDS (Information Delivery Specification) validation | Later | P2 | New scope, no existing framework; sequenced after native viewer parity + editing (see §4.1). |
| Build | Portable build | Done/Partial | P0 | Must include executable, assets, scripts and docs. Native viewer adds `ifcopenshell`/`shapely`/`lark`/`isodate` as bundled dependencies - verify portable build size/reproducibility. |

Status values:

```text
Done / Partial / MVP / Planned / Later / Blocked / Deprecated
```

## 9. Functional requirements

### 9.1 File management

Requirements:

- User can select Source IFC.
- User can select or auto-generate Output IFC.
- UI prevents Source IFC and Output IFC from being the same path.
- `Run` remains disabled until Source IFC exists.
- Last selected folder should be remembered where possible.
- User can switch between source and output validation workflows.

Acceptance criteria:

- Running without Source IFC is impossible through UI.
- Output filename is suggested automatically.
- Attempting to overwrite source model produces a blocking error.
- Missing file path produces a clear message, not a traceback-only failure.

### 9.2 Processing pipeline

Requirements:

- Pipeline follows the 14-step sequence defined in `CLAUDE.md` and `ARCHITECTURE.md`.
- User can enable or disable individual steps.
- Disabled steps do not execute.
- Processing runs outside the main UI thread.
- Processing writes an output IFC and a report.

Acceptance criteria:

- Running with all steps enabled produces an output IFC.
- Running with one step disabled skips that exact step.
- Processing failure displays a user-readable error and keeps traceback in log/report.
- UI stays responsive during processing.

### 9.3 Spatial structure

Requirements:

- Elements can be reassigned to storeys based on selected source parameter.
- Supported source candidates: `Level`, `IfcSpatialContainer.Level`.
- User can manually override `Project`, `Site` and `Building` names.
- If override fields are empty, existing automatic naming logic is used.

Acceptance criteria:

- Storey reassignment works for a model with valid `Level` data.
- Storey reassignment works for a model with valid `IfcSpatialContainer.Level` data.
- Missing source values are reported and do not crash processing.
- Manual spatial names appear in output IFC.

### 9.4 Pset and parameter visibility

Requirements:

- User can scan visible Psets from the selected IFC.
- User can select full Psets.
- User can select individual parameters within Psets.
- Critical Psets needed by the pipeline are protected from accidental disabling.
- UI shows scanned group and parameter counts.

Acceptance criteria:

- `All` selects all non-blocked Psets/parameters.
- `None` deselects all non-critical Psets/parameters.
- Critical Psets remain enabled or produce a blocking warning.
- Output IFC does not contain removed Pset relations for non-allowed Psets.

### 9.5 Excel export

Requirements:

- Export includes all relevant IFC elements.
- Export includes stable `STEP ID`.
- Export includes actual IFC class.
- Export includes grouped attributes and Pset values.
- Export includes synthetic `Product` group for fields such as `Product Name`, `Description`, `Object Type`, `Tag`.
- Editable columns are visually highlighted.

Acceptance criteria:

- XLSX contains one row per exported element.
- `STEP ID` is present and not empty for each row.
- IFC class is exported as read-only data.
- Editable columns are clearly styled.
- Source IFC is not modified during export.

### 9.6 Excel import

Requirements:

- Import matches rows by `STEP ID`.
- Import does not rely on sheet index.
- Import stays conservative and predictable in v1.
- If missing Psets or parameters are created for supported groups, that behavior must be explicit and documented.
- Import produces a report with updated, skipped and failed values.

Acceptance criteria:

- Reordered Excel rows still import correctly.
- Missing `STEP ID` rows are skipped and reported.
- Unknown `STEP ID` rows are skipped and reported.
- Read-only columns are not written back.
- Blank cells are treated according to `EXCEL_CONTRACT.md`.

### 9.7 Viewer validation

Requirements:

- User can load the IFC model in the embedded viewer.
- IFC structure tree loads in the background.
- Viewer click selects an element and updates Details.
- Tree row click selects active element and updates Details.
- Checkbox selection supports multi-selection without changing the active Details row.
- Double-click zooms to selection.
- Properties panel displays available Pset data.

Acceptance criteria:

- Clicking in viewer keeps selection visible and does not clear after delayed tree expansion.
- Clicking in tree does not create a feedback loop.
- Checkbox multi-selection highlights multiple elements without stealing active row focus.
- Pset properties are resolved through the relation indexer, not direct `getItemsData` only.

## 10. MVP scope

MVP includes:

- one-file processing;
- 14-step cleanup pipeline;
- spatial reassignment using selected source;
- Project / Site / Building rename;
- Pset and parameter visibility control;
- Excel export;
- safe basic Excel import;
- embedded viewer validation;
- portable build;
- processing report.

MVP excludes:

- batch folder processing;
- model comparison;
- cloud sharing;
- geometry/shape editing (as opposed to attribute/structural editing, which is in scope - see §4.1);
- advanced rule profiles for every IFC class.

Multi-IFC sessions, BCF and IDS validation are no longer permanent MVP exclusions (see §4.1) but are not part of the current work cycle either - they follow native-viewer navigation/selection/editing parity.

## 11. Roadmap

Current viewer hardening work is tracked in `docs/audit/VIEWER_7_10_ROADMAP.md`.

### Stage 1 - Stabilize core

- Harden file handling.
- Stabilize 14-step pipeline.
- Improve progress/report clarity.
- Protect critical Psets.
- Finalize Excel contract v1.
- Validate output in Trimble Connect.

### Stage 2 - Native viewer: navigation, selection, visibility (done)

- Spike: measured `ifcopenshell.geom.iterator` throughput/memory on the real ~388 MB / ~3.6M-entity validation model - `hybrid-cgal-simple-opencascade` kernel, ~25s full extraction.
- Streaming geometry pipeline for full-model loading (native viewer), replacing the old element-capped preview - confirmed on the real model.
- Reused `ifc_visibility.py`'s renderer-agnostic assembly-aware id-expansion unchanged to drive the native viewer's selection; the legacy tree's echo-window and anchor-based multi-select were deliberately not ported (the native tree's simpler, non-lazy architecture doesn't need them - see `docs/DECISIONS.md` #18).
- Implemented `Hide` / `Isolate` / `Show all` / `Transparent` for real in the native viewer, plus click-to-select and tree checkboxes/Ctrl-Shift multi-select.

### Stage 3 - Native viewer: live editing

- Attribute/Pset editing session with explicit Save, reusing `IfcProcessor.modify()`/`add()` and the Excel-import mutation patterns.
- Structural editing: reassign storey, group/regroup into assembly, reusing `reassign_storeys()`/`create_assemblies()` mechanics.
- Incremental `IfcStructureIndex` updates so edits don't require a full model re-parse.
- Shared edit-policy rules (protected fields, clear semantics) reused between Excel import and native-viewer editing - do not diverge into two rule sets.
- Retire the legacy embedded (That Open/Fragments) viewer once the native viewer reaches parity and editing is proven stable on real models.

### Stage 4 - Collaboration extensions

- Multi-IFC session (federation, cross-model selection/visibility).
- Model comparison.
- BCF workflow.
- IDS (Information Delivery Specification) validation.
- Shared issue/viewpoint workflows.

Detailed design for Stage 4 items is intentionally deferred until Stage 2/3 are proven on real models - see `docs/DECISIONS.md`.

## 12. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Regex/manual STEP parsing fails on complex IFC | High | Add test models and report failures clearly. |
| Excel import corrupts data | High | Conservative import, read-only columns, report, backup. |
| Viewer becomes too heavy | Medium | Keep structure-first loading option and background work. |
| Native viewer geometry pipeline can't scale to real large models (~3.6M entities) | High | Spike/measure `ifcopenshell.geom.iterator` throughput before committing to the streaming design; see `docs/DECISIONS.md`. |
| Live editing in the native viewer corrupts IFC data (STEP ID/GlobalId/class, blank-vs-clear semantics) | High | Reuse the same protected-field/clear-sentinel policy already proven in `EXCEL_CONTRACT.md`, don't build a second rule set. |
| Two parallel viewers (legacy + native) drift in selection/visibility behavior during the transition | Medium | Extract the renderer-agnostic selection state machine into a shared module used by both, not duplicated logic. |
| Roadmap overload | High | Stage 4 (multi-IFC, BCF, IDS, comparison) stays deferred until native viewer navigation/selection/editing parity is proven. |
| Pset rules vary by project | Medium | Use profiles later; keep MVP rules transparent. |
| Trimble Connect behavior differs by IFC export setup | Medium | Validate against real project examples. |

## 13. Success criteria

MVP is successful if:

- processed IFC displays readable spatial structure in Trimble Connect;
- elements are assigned to expected storeys for supported source parameters;
- user can run selected processing steps without UI freezing;
- user can control visible Psets and parameters;
- Excel export produces a stable and understandable workbook;
- Excel import safely updates existing values by `STEP ID`;
- viewer supports model validation, selection and Properties without feedback-loop bugs;
- portable build launches on a target machine with required assets and scripts.

## 14. LinkedIn/product story

The product should be communicated as practical BIM data cleanup, not as a technical parser.

Recommended external message:

```text
Most teams treat IFC export as the final step.
It is not.
IFC export is where data quality problems become visible:
wrong storeys, noisy Psets, duplicate groups and missing object data.
We are building a desktop tool to clean and validate Revit IFC files before they reach Trimble Connect.
```

Short tagline:

```text
IFC cleanup before coordination.
```
