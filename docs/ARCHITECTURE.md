# Architecture: REVIT-IFC Processor

## 1. Purpose

This document explains how the application is structured technically. Product requirements live in `PRD_IFC_Manager.md`; agent-specific instructions live in `../CLAUDE.md`.

The architecture supports one main workflow:

```text
Revit IFC -> cleanup and normalization -> validation -> Trimble Connect-ready IFC
```

## 2. Application layers

```text
Qt Desktop UI
  -> Processing orchestration
  -> Manual IFC STEP parser / writer
  -> Entity and relationship indexes
  -> Processing steps
  -> Excel export/import scripts
  -> Embedded viewer bridge
  -> Cached IFC structure backend
  -> That Open / Fragments runtime
```

### 2.1 Qt Desktop UI

Main file:

```text
process_ifc_qt.py
```

Responsibilities:

- file selection;
- script/scenario selection;
- processing step toggles;
- progress and log display;
- Pset visibility tree;
- spatial rename inputs;
- Excel export/import controls;
- native viewer-process launch and fallback routing;
- IFC structure tree and Details panel;
- JS bridge integration with legacy embedded viewer runtime.

`process_ifc_qt.py` is now a thin compatibility wrapper that can launch either the host UI or the native viewer-process and keeps the historical entrypoint stable. The large `IfcViewerPanel` and `MainWindow` classes live in `process_ifc_qt_app.py`, while the following supporting pieces remain in their own modules (flat files in the repo root, imported back by the UI implementation):

- `ifc_structure_index.py` - `IfcStructureEntry` / `IfcStructureIndex`, the IFC hierarchy graph used by the structure tree and Details panel.
- `ifc_visibility.py` - selection/visibility id resolution helpers used when syncing tree, checkbox and viewer selections.
- `viewer_web.py` - `ViewerBridge` (QWebChannel JS<->Python bridge) and `ViewerWebPage` (console message capture).
- `viewer_ipc.py` - `NativeViewerController` and JSON-lines helpers for the separate native viewer-process.
- `native_viewer_app.py` - native viewer-process window: structure tree with checkboxes/Ctrl-Shift multi-select, full-model streaming 3D geometry (via `native_geometry_stream.py`), click-to-select, and real selection/visibility (Hide/Isolate/Show All/Transparent) - see §2.7 below for its own internal architecture.
- `native_geometry_stream.py` - streaming `ifcopenshell.geom.iterator`-based full-model geometry extraction, per-IFC-type grouping, binary chunk serialization for transfer to the native viewer's JS scene.
- `workspace_server.py` - `WorkspaceFileServer` and the `WORKSPACE_SERVER` singleton that serves local files to the embedded WebEngine viewer.
- `qt_workers.py` - background `QObject` workers (`ProcessingWorker`, `ExcelScanWorker`, `ExcelExportWorker`, `ExcelImportWorker`, `StructureIndexWorker`) plus `available_scripts()`/`load_xlsx_importer()`.

`MainWindow` is assembled from mixins via multiple inheritance (`class MainWindow(MainWindowStepsMixin, MainWindowSpatialMixin, MainWindowVisiblePsetsMixin, MainWindowExcelMixin, QMainWindow)`), each holding the methods for one tab/section while sharing the same `self` state - no attribute paths change, so cross-tab calls (e.g. `run()` reading `selected_steps()`/`spatial_name_overrides()`) keep working through the MRO:

- `main_window_steps_mixin.py` - script/scenario selection and processing-step checkboxes.
- `main_window_spatial_mixin.py` - Project/Building/Site rename overrides and saved templates.
- `main_window_visible_psets_mixin.py` - the "Visible Psets in IFC" tree.
- `main_window_excel_mixin.py` - the Excel Export/Import tab.

`IfcViewerPanel` is likewise assembled from mixins via multiple inheritance (`class IfcViewerPanel(ViewerPanelDetailsMixin, ViewerPanelTreeMixin, ViewerPanelBridgeMixin, ViewerPanelSelectionMixin, QWidget)`):

- `viewer_panel_details_mixin.py` - Details panel (Properties/Location/Classification/Relations via `IfcRelationsIndexer`).
- `viewer_panel_tree_mixin.py` - IFC structure tree (`QTreeWidget` build/style/lazy-load).
- `viewer_panel_bridge_mixin.py` - WebEngine/QWebChannel glue (page lifecycle, toolbar/visibility actions, JS runner).
- `viewer_panel_selection_mixin.py` - selection synchronization between viewer clicks, tree clicks and checkboxes; owns the feedback-loop protections from `docs/DECISIONS.md` (echo window on viewer-origin clicks, silent mode for tree-origin sync, checkbox selection kept isolated from the active row/Details panel). Extracted last and verified with manual QA on a real model per `docs/qa/REAL_IFC_VALIDATION_RESULT_001_VIEWER_QA.md` before being considered stable.

`IfcViewerPanel` itself keeps `__init__`, `_build_ui`, preview loading/refresh orchestration (`refresh_preview`, `_load_structure_async`, `shutdown`), and `_render_html`. The embedded viewer's actual HTML/JS/CSS lives in `assets/viewer/legacy_viewer_template.html` (a plain static file, not a Python f-string); `_render_html` computes a handful of per-load values (title/status/path/import-map strings) and `_render_legacy_viewer_html()` substitutes them into `__TOKEN__` placeholders in that file via a cached, class-level template read. The native viewer's equivalent (`GeometryPreviewWidget._make_html` in `native_viewer_app.py`) follows the same pattern against `assets/viewer/native_viewer_template.html`, substituting only the initial-meshes JSON payload.

### 2.2 Core processing pipeline

Main file:

```text
process_ifc.py
```

Responsibilities:

- read IFC STEP text;
- build useful indexes where needed;
- run selected processing steps;
- write output IFC;
- produce processing report.

The manufacturer/hardware catalog used by `apply_catalog()` (step 9) lives in `manufacturer_catalog.json` at `ROOT` (same convention as `spatial_templates.json`, see §6/§7), not hardcoded in this file - `load_catalog()` reads it once at import time and falls back to an empty catalog (with a printed warning, non-fatal) if the file is missing or malformed. This is the one piece of external-file I/O this module does; it does not change the "manual STEP text parsing, no `ifcopenshell`" decision for the IFC entity data itself (`docs/DECISIONS.md` #3/#14/#19).

Structured processing reports are built by the shared helper:

```text
processing_report.py
```

Responsibilities:

- build a structured processing payload;
- render Markdown summary text;
- write JSON and Markdown report files next to the output IFC.

### 2.3 Shared pipeline definitions

File:

```text
process_ifc_ui.py
```

Responsibilities:

- pipeline paths (`ROOT`, `SOURCE_DIR`, `OUTPUT_DIR`, `XLSX_EXPORTER`);
- `STEP_DEFS` (shared step definitions used by the Qt UI);
- dynamic script loaders (`load_processor_class`, `load_xlsx_exporter`).

The module used to also host a legacy tkinter UI (`IfcUi` class, `main()`); that dead code was removed since nothing in the active application called it (`open_ifc_ui.bat` launches `process_ifc_qt.py`, not this file). The pre-cleanup version is preserved in git history.

Do not remove this file without checking whether the Qt UI still imports definitions from it.

### 2.4 Excel scripts

Files:

```text
scripts/export_ifc_elements_to_xlsx.py
scripts/import_ifc_elements_from_xlsx.py
```

Responsibilities:

- export IFC element data to workbook;
- preserve `STEP ID` for roundtrip;
- group attributes and Psets;
- highlight editable columns;
- import edited values safely;
- return import/export stats for UI/reporting.

Detailed rules are defined in `EXCEL_CONTRACT.md`.

### 2.5 Embedded viewer

Stack:

- That Open / Fragments (`@thatopen/components@3.4.0`, `@thatopen/fragments@3.4.5`, Three.js r182, `camera-controls`, all loaded from unpkg at runtime);
- JavaScript runtime embedded in Qt web view;
- Python JS bridge;
- IFC structure tree and Details panel in Qt.

The viewer is a validation workspace. It should not drive MVP scope beyond validation needs.

Assembly behavior in the structure tree:

- `IFCELEMENTASSEMBLY` is treated as a real tree node, not a visual-only group.
- Assemblies are shown under their storey inside an `Assemblies` group when present.
- Child elements are resolved through IFC aggregation relationships, not visual grouping.
- Clicking an assembly keeps selection sync stable while highlighting the assembly's child elements.
- Element/Assembly selection mode (`toggle_selection_mode`) resolves through `collect_structure_selection_ids()` (`ifc_visibility.py`) for both tree-origin and viewer-origin clicks; in assembly mode it walks `assembly_parent_by_child` up to the topmost assembly ancestor before expanding the selection, so members of nested assemblies still select the whole outer assembly.

Structure tree selection:

- Single-selection `QTreeWidget` (`QAbstractItemView.SingleSelection`), deliberately kept separate from the checkbox multi-selection basket (see `docs/DECISIONS.md`).
- Ctrl+click and Shift+click add an Explorer-style multi-selection layer on top of that, implemented entirely in `viewer_panel_selection_mixin.py` (`_multi_selected_entity_ids`, `_multi_selected_items`, `_selection_anchor_item`, `_handle_structure_item_multi_click`, `_collect_visible_range_items`), independent from the checkbox basket.

Rendering/visibility notes (see `docs/DECISIONS.md` for the bug history behind these):

- The renderer (`OBC.SimpleRenderer`) is constructed with `{ logarithmicDepthBuffer: true }` to avoid z-fighting between thin embedded geometry (rebar) and solid elements at distance; camera near/far clip planes are also recomputed continuously from the live camera-to-target distance (on `camera.controls`'s `"update"` event), not just at discrete fit/selection moments.
- The 3D grid is hidden by default and toggled through `grid.config.visible` (`OBC.Grids.list.get(world.uuid)`) - the grid object has no `.visible`/`.three.visible` property directly.
- `Hide` / `Isolate` / `Show All` / `Transparent` are dispatched generically through `_dispatch_visibility_action()` / `window.__viewerVisibilityController`. `Transparent` only fades color/alpha; it does not disable depth-write, so a transparent element still occludes geometry behind it (a library limitation, not a bug in this codebase) - `Hide` is the correct tool for "see what's behind/inside".

### 2.6 Cached structure backend

File:

```text
ifc_backend.py
```

Responsibilities:

- cache IFC structure snapshots for the tree;
- reduce repeated viewer-side data reads;
- provide lightweight structure data for the UI.

### 2.7 Native viewer (Step 1/2 done, see `docs/DECISIONS.md` #14/#17/#18)

Separate `QProcess` subprocess (`native_viewer_app.py`), speaking JSON-lines IPC with the host via `viewer_ipc.py`. Deliberately process-isolated from the host, protecting the rest of the app from IfcOpenShell/OpenCASCADE crashes on malformed geometry - do not casually give this up for cosmetic single-window embedding.

Geometry loading flow:

```text
IFC file
  -> native_geometry_stream.stream_geometry() (ifcopenshell.geom.iterator,
     hybrid-cgal-simple-opencascade kernel, per-IFC-type grouping)
  -> binary chunks written to a per-session cache dir, served over a local
     HTTP server (WorkspaceFileServer, own instance per process)
  -> JS scene fetch()es each chunk, accumulates one merged
     THREE.BufferGeometry per IFC type (not per element)
  -> Z-up -> Y-up rotation, convert-back-units for real-world scale,
     logarithmicDepthBuffer + adaptive near/far clipping
```

Selection/visibility flow:

```text
Tree click / checkbox toggle / 3D raycast hit
  -> collect_structure_selection_ids() (ifc_visibility.py, reused unchanged,
     assembly-aware expansion)
  -> _apply_selection(ids) (tree highlight, Details for the active row only,
     geometry_preview.set_selection(ids))
  -> JS __setSelection/__setVisibility -> per-type geometry.groups rebuilt
     from entityRanges (Step 1 scaffolding) + a small multi-material array
     (normal/selected/transparent/hidden) - no vertex/index buffer rebuild
```

Click-to-select: a `THREE.Raycaster` on `pointerdown`/`pointerup` (with a movement threshold to distinguish a click from an `OrbitControls` drag) resolves a hit's `faceIndex` to an `entityId` via binary search over the hit mesh's `entityRanges`, then reports back to Python through `ViewerBridge`/`QWebChannel` (reused unchanged from `viewer_web.py`, the same pattern the legacy viewer uses).

Selection highlight is a flat, solid color (`#00d5ff`), matching the legacy viewer's own selection material exactly - not a tint over the element's type color.

The native viewer's own structure tree is a second, independent tree from the host's `IfcViewerPanel` tree - it has its own checkboxes and Qt `ExtendedSelection`-based Ctrl/Shift multi-select (not a port of the legacy tree's anchor-based logic, which exists to handle lazy tree population that the native tree doesn't have) and its own `blockSignals()`-guarded programmatic-mutation pattern instead of the legacy viewer's time-boxed echo-window (the native tree has only one signal-emitting widget, so blocking signals at the mutation source is sufficient - see `docs/DECISIONS.md` #18 for the full reasoning). Any operation that can touch a large fraction of a ~24,550-node real tree (checkbox cascade, full-tree scans) yields to the Qt event loop periodically to avoid tripping Windows' `ApplicationHang` watchdog; tree column widths are fixed/`Interactive`, not `ResizeToContents` (which would recompute per-row-insert at that scale).

Visibility action buttons (Hide/Isolate/Show All/Transparent) live only on the host side, dispatched over IPC (`NativeViewerController.set_visibility`) - the native window itself has no local visibility UI by design.

## 3. Data flow: processing

```text
Source IFC file
  -> read STEP text
  -> parse entity lines
  -> identify key IFC entities
  -> optionally scan Psets and parameters
  -> apply selected processing steps
  -> write Output IFC
  -> write processing report
```

Key IFC entities:

- `IFCPROJECT`
- `IFCSITE`
- `IFCBUILDING`
- `IFCBUILDINGSTOREY`
- `IFCRELAGGREGATES`
- `IFCRELCONTAINEDINSPATIALSTRUCTURE`
- `IFCRELDEFINESBYPROPERTIES`

## 4. Processing pipeline

The current documented processing sequence is:

1. `Remove IFCGROUP / IFCRELASSIGNSTOGROUP`
2. `Reassign elements to correct storeys`
3. `Rename spatial elements`
4. `Remove relations to non-allowed psets`
5. `Filter properties inside allowed psets`
6. `Create assemblies from Assembly param`
7. `Fix invalid input names`
8. `Remove duplicate Revit assemblies`
9. `Normalize Pset_Common`
10. `Fill General Attributes.ObjectType`
11. `Fill Manufacturer Info.ProductName`
12. `Apply manufacturer catalog`
13. `Fill FALSE for boolean props`
14. `Remove empty property values`

Architectural rule:

- Keep this order stable unless a change is intentional, tested and documented.
- The actual configured processing pipeline may include intermediate numbered actions such as `5.5`, `5.6`, `5.7`, `5.8`, or `11.5` depending on the selected script / `STEP_DEFS`.

### 4.1 Destructive cleanup boundary

`hide_trimble_extra_groups()` is not a viewer-only hide operation. It deletes all matching `IFCRELDEFINESBYTYPE`, `IFCRELASSOCIATESMATERIAL`, and `IFCPRESENTATIONLAYERASSIGNMENT` entities from Output IFC. This can remove type, material, and layer semantics needed by non-Trimble consumers. Treat this step as explicit destructive project policy and validate affected relationships on representative IFC2x3 and IFC4 fixtures.

### 4.2 Validation boundary

`IfcProcessor.validate()` is a post-processing product-rule check. It returns text messages and does not currently provide complete IFC schema validation, stable rule IDs, structured severities, element-linked issues, cancellation, or certification. An `OK` processing report therefore means that configured cleanup expectations passed; it does not prove full IFC conformance.

## 5. Spatial structure architecture

Spatial correction depends on:

- selected source parameter;
- current IFC spatial relations;
- available storey names;
- optional manual overrides for Project / Site / Building.

Supported storey source candidates:

- `Level`;
- `IfcSpatialContainer.Level`.

Expected target structure:

```text
Project
  -> Site
    -> Building
      -> Storey
        -> Elements
```

## 6. Pset visibility architecture

The Pset workflow has two layers:

1. scan available Psets and parameters;
2. write filtered IFC by removing unwanted Pset relations/properties.

Rules:

- Pset-level and parameter-level selection must both be supported.
- Critical Psets needed by pipeline logic must be protected.
- Non-allowed Pset relations are removed from output IFC.
- Parameters inside allowed Psets may be filtered.

## 7. Excel roundtrip architecture

Export flow:

```text
Output or Source IFC
  -> element scan
  -> STEP ID / actual IFC class / identity fields
  -> grouped attributes and Psets
  -> XLSX workbook
```

Import flow:

```text
Input IFC + edited XLSX
  -> find worksheet by STEP ID
  -> match rows by STEP ID
  -> validate editable fields
  -> update existing values
  -> write Output IFC
  -> return import stats / UI report
```

Do not match Excel rows by row index.

Safe v1 rule:

```text
Blank cell = no change
<CLEAR> = intentional clear
```

## 8. Viewer architecture

Viewer loading flow:

```text
IFC file
  -> Fragments model
  -> viewer metadata cache
  -> structure tree
  -> selection bridge
  -> Qt Details panel
```

Selection flows:

### Viewer-origin selection

```text
3D click
  -> JS reportElementClick(payload)
  -> Python _sync_selected_element_panel
  -> Qt Details update
  -> structure tree active row update
```

### Tree-origin selection

```text
Tree row click
  -> active entity set
  -> Details update
  -> silent viewer selection
  -> viewport focus restore
```

### Checkbox multi-selection

```text
Checkbox toggle
  -> selection basket update
  -> viewer multi-highlight
  -> active row and Details unchanged
```

### Ctrl/Shift tree multi-selection

```text
Ctrl+click or Shift+click on a tree row
  -> multi-selection item/entity list update (independent from checkbox basket)
  -> merged selection ids (assembly-expanded per selection mode)
  -> silent viewer sync
  -> Details shows last-clicked element, with a "+N more" suffix when N > 1
```

## 9. Viewer Pset resolution

Important rule:

```text
model.getItemsData([localId]) does not return Psets directly.
```

To display Pset data:

1. Run `OBC.IfcRelationsIndexer.process(model)` after model load.
2. For an element localId, get `IsDefinedBy` relations.
3. Resolve Pset entities.
4. Resolve `HasProperties` relations.
5. Read property names and nominal values.
6. Send serialized Pset payload to Python Details panel.

## 10. Performance principles

- Processing must not block the main UI thread.
- IFC structure should load in the background for large models.
- Viewer metadata should be cached within the loaded model session.
- Repeated selection should avoid repeated heavy `getItemsData` calls.

## 11. Constraints

- The core cleanup pipeline (`process_ifc.py`) uses manual STEP parsing and regex/string processing - this does not change, see `docs/DECISIONS.md` #3/#14.
- `ifcopenshell` is an approved dependency, but scoped specifically to the native viewer's geometry/editing code path (§2.7) - it is not used by the core pipeline's parsing/writing.
- Manual STEP parsing limits schema-level safety and requires strong test coverage.
- IFC2x3/IFC4 differences must be handled conservatively.
- Revit export behavior may vary by exporter version and project setup.

## 12. Output artifacts

Expected processing outputs:

- output IFC;
- processing report;
- optional exported XLSX;
- optional import stats / UI log.

Reports should be human-readable and useful for QA, not only debug logs.

### 12.1 Structured processing reports

`process_ifc_qt.py` writes structured reports next to `Output IFC` in addition to the existing text log:

- `output.with_suffix(".report.json")`
- `output.with_suffix(".report.md")`
- `output.with_suffix(".report.txt")`

The worker keeps the existing `.report.txt` behavior and adds structured JSON/Markdown reports for downstream tooling and QA review.
