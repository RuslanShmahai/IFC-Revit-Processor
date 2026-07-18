# Architecture Audit

## Executive Summary

The current codebase is no longer a single pipeline with a single viewer. It is a layered desktop application with:

- a manual STEP parsing/mutation core in `process_ifc.py`;
- a cached structure snapshot path in `ifc_backend.py` and `ifc_structure_index.py`;
- a host Qt app split into mixins in `process_ifc_qt_app.py` and the `viewer_panel_*` modules;
- a separate native viewer subprocess in `native_viewer_app.py` driven over JSON-lines IPC by `viewer_ipc.py`;
- Excel export/import scripts that partly reuse the core model, but also contain their own parsing and transformation logic.

That shape is intentional and mostly coherent, but there are three architectural pressure points worth tracking:

1. The legacy viewer and the native viewer still duplicate selection/visibility state handling during the transition.
2. The Excel exporter still has an independent STEP parser, which is a second source of truth for IFC text interpretation.
3. Some cleanup steps in `process_ifc.py` make project-specific structural deletions that are powerful enough to behave like data-loss operations if misapplied.

The smallest viable architectural improvements are not a rewrite. They are:

- keep consolidating display helpers and identity semantics into the shared index/back-end layer;
- move more selection/visibility policy into shared renderer-agnostic helpers instead of duplicated UI logic;
- treat destructive pruning steps as explicitly scoped policy with stronger regression coverage;
- keep snapshot/viewer caches strictly derived from the canonical STEP text model.

## Current Architecture

### Reconstructed Layering

```text
Source IFC STEP text
  -> IfcProcessor (manual parse/mutate/write)
  -> processing steps in process_ifc.py
  -> Output IFC
  -> processing report
  -> optional Excel export/import round-trip
  -> viewer snapshot/cache layer
  -> legacy embedded viewer or native viewer subprocess
```

### Main Ownership Boundaries

- `process_ifc.py` owns canonical IFC parsing, mutation, write-back, and step execution.
- `ifc_backend.py` owns snapshot construction and cache-file selection.
- `ifc_structure_index.py` owns hierarchy reconstruction and all display helpers shared by live processing and snapshots.
- `process_ifc_qt_app.py` owns the host desktop shell and the embedded-viewer orchestration.
- `viewer_panel_details_mixin.py`, `viewer_panel_tree_mixin.py`, `viewer_panel_selection_mixin.py`, and `viewer_panel_bridge_mixin.py` split the host viewer UI into layout, tree, details, and synchronization responsibilities.
- `native_viewer_app.py` owns the subprocess viewer window, its internal tree, its geometry preview, and IPC command handling.
- `viewer_ipc.py` owns the host-to-subprocess JSON-lines transport.
- `scripts/export_ifc_elements_to_xlsx.py` and `scripts/import_ifc_elements_from_xlsx.py` own Excel serialization and mutation.

### IFC Processing Pipeline

1. Read STEP text.
2. Parse entity lines into `IfcProcessor`.
3. Apply selected cleanup steps.
4. Write output IFC.
5. Optionally export Excel or build viewer snapshot data from the same underlying IFC model.

The current processing code still treats the manual parser as the canonical implementation for the cleanup pipeline. That is consistent with `docs/DECISIONS.md` decision #3 and with the architecture docs.

### Module Responsibility Map

| Area | Primary file(s) | Current role |
|---|---|---|
| Core parse/mutate/write | `process_ifc.py` | Canonical IFC text pipeline and step execution |
| Reports | `processing_report.py` | Structured run summaries next to output IFC |
| Snapshot backend | `ifc_backend.py` | Cacheable structure snapshot generation |
| Hierarchy/index model | `ifc_structure_index.py` | Tree, details, identity, and display helpers |
| Host Qt UI | `process_ifc_qt_app.py` | App orchestration and viewer switching |
| Embedded viewer sync | `viewer_panel_*.py` | Bridge, tree, details, selection coordination |
| Native viewer process | `native_viewer_app.py` | Subprocess window, internal tree, 3D preview, IPC command handling |
| Native IPC | `viewer_ipc.py` | QProcess wrapper and JSON-lines protocol |
| Excel export | `scripts/export_ifc_elements_to_xlsx.py` | Workbook generation and export report |
| Excel import | `scripts/import_ifc_elements_from_xlsx.py` | Workbook reading and IFC mutation |

### Sources of Truth

| Domain | Current source of truth | Notes |
|---|---|---|
| IFC entity text | `IfcProcessor` / STEP source | Canonical for the cleanup pipeline |
| Hierarchy and display labels | `ifc_structure_index.py` helpers | Shared by live and snapshot paths |
| Viewer selection state | UI runtime state | Transient, derived, not persisted as truth |
| Snapshot cache | `.cache/ifc/*.json` | Derived, versioned, disposable |
| Native geometry chunks | `.cache/native_viewer_geometry/*` | Derived session cache |
| Excel workbook | Exported derived representation | Editable, but not canonical IFC truth |

## Findings

### Prioritized Backlog

| Severity | Finding | Files | Evidence | Failure scenario | Maintenance impact | Recommended correction | Regression risk |
|---|---|---|---|---|---|---|---|
| High | Two viewer implementations still encode the same selection/visibility story in different places | `viewer_panel_selection_mixin.py`, `viewer_panel_tree_mixin.py`, `native_viewer_app.py`, `docs/DECISIONS.md` | Legacy host selection logic (`viewer_panel_selection_mixin.py:27-322`) and native viewer selection/tree logic (`native_viewer_app.py:567-699`, `native_viewer_app.py:992-1009`) both maintain identity expansion, echo suppression, and merge semantics in separate forms | A future fix lands in one viewer and not the other, causing visible drift in click, checkbox, or visibility behavior | Every behavior bug becomes a two-codepath bug | Keep shared renderer-agnostic policy in `ifc_visibility.py` and continue extracting non-UI selection rules into shared helpers | Low if extracted incrementally; medium if behavior is normalized too aggressively |
| High | Excel export still has an independent STEP parser | `scripts/export_ifc_elements_to_xlsx.py`, `process_ifc.py` | Export script re-parses STEP with its own `read_ifc_report_data()` (`scripts/export_ifc_elements_to_xlsx.py:343-532`) instead of using `IfcProcessor` | Parser drift can make exported rows disagree with the canonical processing model, especially for nested relations and edge-case STEP syntax | Harder to reason about round-trip identity and bug fixes | Keep the exporter's parser narrowly scoped and add parity tests against `IfcProcessor` for identity, property, and containment extraction | Medium; any refactor risks changing workbook output |
| High | `hide_trimble_extra_groups()` performs unconditional structural deletions | `process_ifc.py` | The method deletes every `IFCRELDEFINESBYTYPE`, `IFCPRESENTATIONLAYERASSIGNMENT`, and `IFCRELASSOCIATESMATERIAL` entity it sees (`process_ifc.py:1215-1234`) | A project with a different downstream consumer loses relationships that may matter outside the Trimble-specific cleanup goal | This is a true destructive policy point, not just a cosmetic filter | Keep it as explicit project policy, and add regression fixtures proving the intended deletions while protecting unrelated relations | Medium; tightening the scope may reveal hidden assumptions in tests |
| Medium | Property display unwrapping is narrower than the data model | `ifc_structure_index.py`, `scripts/export_ifc_elements_to_xlsx.py`, `scripts/import_ifc_elements_from_xlsx.py` | `property_display_value()` only unwraps `IFCTEXT`, `IFCLABEL`, and `IFCIDENTIFIER` (`ifc_structure_index.py:86-105`) | Boolean, enum-like, or numeric property values can appear raw or inconsistent in Details and snapshot-backed views | Users may misread values that are semantically valid but formatted differently | Expand the shared display helper to cover the common IFC scalar wrappers used by the UI | Low; display-only if done carefully |
| Medium | Snapshot caching is deterministic but has no eviction policy | `ifc_backend.py`, `native_viewer_app.py` | Snapshot files are written to `.cache/ifc` with no rotation or pruning (`ifc_backend.py:22-27`, `ifc_backend.py:139-156`); native viewer keeps separate geometry chunk caches in `.cache/native_viewer_geometry` (`native_viewer_app.py:50`, `native_viewer_app.py:912-925`) | Repeated large-model work can accumulate orphaned cache files over time | Disk usage and cache hygiene become maintenance chores | Add lightweight cache pruning by age or count, but keep cache invalidation keyed to source fingerprint and schema | Low |
| Medium | Hardcoded rename/validation policy is coupled to one project vocabulary | `process_ifc.py` | `NAME_RENAMES` and `STOREY_COND_RENAME` are fixed constants (`process_ifc.py:151-156`) and `validate()` checks against `VISIBLE_PSETS`/`INTERNAL_PSETS` (`process_ifc.py:1236-1295`) | A second project or a future ruleset can inherit hidden assumptions from the current data | The pipeline becomes less reusable and more surprising to tune | Move project-specific rename policy behind configuration while keeping the current defaults | Low if the defaults remain unchanged |
| Low | The manual cleanup pipeline and the Excel exporter both own identity logic | `process_ifc.py`, `scripts/export_ifc_elements_to_xlsx.py`, `scripts/import_ifc_elements_from_xlsx.py` | STEP IDs, GlobalIds, and product fields are handled in more than one module | Identity bugs are harder to localize when changes are made | Adds review friction, but not immediate user harm | Centralize small identity helpers where feasible without forcing a large refactor | Low |

## Proposed Target Architecture

The smallest useful target is a two-tier model:

1. Canonical IFC model layer.
2. Derived view/cache layer.

The canonical layer should remain the manual STEP processor and mutator. The derived layer should include:

- structure snapshots;
- viewer tree nodes;
- Excel workbooks;
- viewer IPC payloads;
- geometry chunk caches.

The target state does not require a new framework. It requires stricter ownership:

- all identity-sensitive logic should live close to the canonical model or in shared helpers;
- all display logic should be shared across live and cached views;
- all destructive cleanup policies should be obvious and test-backed;
- derived artifacts should never become an alternate source of truth.

## Incremental Migration Sequence

1. Keep `process_ifc.py` authoritative for parsing and write-back.
2. Expand shared display helpers in `ifc_structure_index.py` instead of duplicating formatting logic in viewers and snapshots.
3. Add parity tests between Excel export/import and `IfcProcessor` for a handful of representative IFC entities.
4. Keep the native viewer and the legacy viewer behavior aligned through shared policy helpers, not duplicated ad hoc fixes.
5. Add explicit tests for destructive cleanup steps such as `hide_trimble_extra_groups()`.
6. Add cache hygiene for `.cache/ifc` and `.cache/native_viewer_geometry` only after behavior is stable.
