# REVIT-IFC Processor - Agent Context

> Communication language: Russian. Technical terms in English are acceptable.

This file is for AI/dev-agent work only. It should contain operational context, critical rules and current project focus. Product requirements live in `docs/PRD_IFC_Manager.md`; architecture lives in `docs/ARCHITECTURE.md`.

## Product position

REVIT-IFC Processor is an IFC cleanup before coordination tool.

Primary workflow:

```text
Revit IFC -> cleanup -> validation -> Trimble Connect-ready IFC
```

**Scope update (2026-07-09, see `docs/DECISIONS.md` #14):** the viewer is being deliberately expanded from a validation-only workspace into a full BIMVision-like navigation/selection/visibility/editing surface, built on a native (IfcOpenShell-based) viewer process (`native_viewer_app.py`), intended to fully replace the embedded That Open/Fragments viewer. Multi-IFC, BCF and IDS validation are confirmed future scope, sequenced after the native viewer proves navigation/selection/editing parity on a real large model. This does NOT relax the core cleanup pipeline's positioning - it changes the viewer's ambition specifically. Do not add "generic viewer" features beyond what `docs/PRD_IFC_Manager.md` §4.1 and `docs/DECISIONS.md` #14 actually authorize.

## Working folder

```text
D:\CODEX-IFC\
```

## Main entry points

- `process_ifc_qt.py` - thin Qt launcher / compatibility wrapper.
- `process_ifc_qt_app.py` - main Qt desktop UI implementation.
- `process_ifc.py` - core IFC processing pipeline.
- `process_ifc_ui.py` - shared pipeline paths, `STEP_DEFS` and script loaders reused by `process_ifc_qt_app.py`/`qt_workers.py`/`workspace_server.py`. The legacy tkinter UI it used to host was removed as dead code; the pre-cleanup version is preserved in git history (commit `477d2f7`).
- `ifc_backend.py` - cached IFC structure snapshot for the viewer tree.
- `scripts/export_ifc_elements_to_xlsx.py` - Excel export.
- `scripts/import_ifc_elements_from_xlsx.py` - Excel import.
- `open_ifc_ui.bat` - development fallback launcher.
- `portable\REVIT-IFC Processor\REVIT-IFC Processor.exe` - portable end-user launcher.

## Legacy files

- `process_ifc_run.py` - legacy duplicate of the processing script.
- `process_ifc_v5.py` / `process_ifc_v6.py` - historical snapshots.

## Current stack

- Python.
- PySide6 / Qt / QSS.
- Manual IFC STEP parsing for the core cleanup pipeline (`process_ifc.py`); this does NOT change - see `docs/DECISIONS.md` #3 and #14.
- `ifcopenshell` (>=0.8.5) is now an approved dependency, scoped specifically to the native viewer's geometry/editing code path (`native_viewer_app.py`, `native_geometry.py`, `native_geometry_stream.py`, `viewer_ipc.py`) - not a replacement for the pipeline's STEP parsing.
- Local Excel export/import scripts.
- Two 3D viewer implementations during the transition: the embedded That Open / Fragments viewer (legacy, being phased out) and the native IfcOpenShell-based viewer process (target, see `docs/DECISIONS.md` #14).

## Current development focus

1. Stabilize the desktop UI.
2. Keep the 14-step processing pipeline predictable.
3. Strengthen Pset and parameter visibility controls.
4. Stabilize Excel export/import around STEP ID and blank-cell semantics.
5. Build out the native viewer: full-model geometry loading at scale (done, Step 1) and selection/visibility parity with the legacy viewer (done, Step 2 - multi-id selection, real Hide/Isolate/Show All/Transparent, click-to-select, tree checkboxes/Ctrl-Shift, all confirmed on the real ~388 MB validation model) are complete; live editing (attributes/Psets, structural relationships) is next - see `docs/DECISIONS.md` #14/#18 for the phased plan and implementation history.
6. Preserve Trimble Connect compatibility.
7. Keep multi-IFC, BCF and IDS validation sequenced strictly after native-viewer parity + editing is proven - do not start design work on them yet.

## Current processing pipeline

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

Do not reorder or remove these steps unless the task explicitly requires it and the side effects are checked.

## Critical data rules

- Preserve `STEP ID` through Excel export/import workflows.
- Blank cell means no change in Excel import; `<CLEAR>` is the explicit clear token.
- Excel import must never match rows by visual row index.
- Excel import must not overwrite `STEP ID`, IFC class or identity fields unless explicitly designed and tested.
- Spatial reassignment must support both `Level` and `IfcSpatialContainer.Level` as source candidates.
- Manual overrides for `Project`, `Site` and `Building` names must remain possible.
- Critical Psets required by the pipeline must not be silently disabled by user visibility settings.
- Output IFC must not overwrite Source IFC.

## Current UI behavior to preserve

- `Run` is disabled until a valid Source IFC exists.
- `Browse`, `Save As` and `Run` use the green accent style.
- `Viewer Controls` are collapsed by default.
- Bottom log is hidden by default to maximize viewer and structure space.
- `Visible Psets in IFC` and `Rename spatial elements` remain visible but hide their content until a model is selected.
- Excel tab is named `Excel Export/Import`.
- Excel tab contains `Input XLSX`, `Output XLSX`, `Copy Output -> Input`, `Export XLSX` and `Import XLSX`.
- IFC structure loads in the background.
- Tree row selection and checkbox multi-selection are separate flows.
- A row click changes active element and Details.
- A checkbox changes the multi-selection basket without stealing active row/details focus.
- Ctrl+click (additive) and Shift+click (range, from a stable anchor) provide Explorer-style multi-selection in the structure tree, independent from the checkbox basket. Anchor resets on a plain click, moves to the clicked row on Ctrl+click, and stays fixed across repeated Shift+clicks.
- After tree-origin selection, focus returns to the 3D viewport so mouse wheel controls the camera.
- The 3D grid is hidden by default (`grid_visibility_checkbox`, unchecked); the camera "View"/"Sides" toolbar was removed entirely.
- `Hide` / `Isolate` / `Show All` / `Transparent` (fixed 40% opacity toggle) act on the active row or checked selection.
- Element/Assembly selection-mode toggle affects both tree-origin and viewer-origin clicks, including members of nested assemblies (walks up to the topmost assembly ancestor).

## Viewer rules

- The viewer uses That Open / Fragments (`@thatopen/components@3.4.0`, `@thatopen/fragments@3.4.5`, loaded from unpkg CDN).
- Tree-origin selection must be sent to the viewer in silent mode to avoid feedback loops.
- Selection metadata is cached for the current viewer session.
- Zoom-to-selection should keep the fallback chain: BoundingBoxer -> model box API -> camera fit fallback.
- `getItemsData([localId])` does not return Psets directly.
- Psets in Properties require `OBC.IfcRelationsIndexer`.
- Do not remove the viewer click synchronization protection described in `docs/DECISIONS.md`.
- The renderer is created with `logarithmicDepthBuffer: true` to prevent z-fighting (thin geometry such as rebar bleeding through solid elements at distance). Do not remove this flag; adjusting near/far clip planes alone does not fix this class of bug (see `docs/DECISIONS.md`).
- `That Open` grid visibility must be controlled via `grid.config.visible` and looked up via `Grids.list.get(world.uuid)` - `grid.visible`/`grid.three.visible` and looking up by the `world` object itself do not exist/work on this library version.
- The `Transparent` visibility action is cosmetic only: the underlying library does not expose a way to disable depth-write for faded elements through its public API, so a transparent element still fully occludes geometry behind it. Use `Hide` when the goal is to see what is behind/inside an element, not `Transparent`.
- Fine, dense geometry (e.g. reinforcement mesh) may not render at large camera distances due to the library's built-in LOD system; this is expected performance behavior, not a bug - it reappears when zooming in.

## Native viewer rules (see `docs/DECISIONS.md` #14/#17/#18 for the full decision record)

Geometry pipeline (Step 1, done):

- Full-model streaming geometry, not a capped preview - `native_geometry_stream.py` uses `ifcopenshell.geom.iterator` with `geometry_library="hybrid-cgal-simple-opencascade"` (~23.6x faster than the default `opencascade` kernel on the real validation model). Never combine `cache-shapes=True` with `num_threads>1` - confirmed segfault.
- Binary chunk transfer over a local HTTP server (`WorkspaceFileServer`), not JSON via `runJavaScript` - required at this vertex/triangle scale.
- The `QWebEngineView` page's base URL must be same-origin/scheme as the chunk HTTP server (mixed-content blocking silently drops every `fetch()` otherwise, with no visible error on the Python side).
- IFC geometry is Z-up; the Three.js scene is Y-up - rotate the loaded-geometry group (not the scene/grid/camera) by `-90°` around X. Also apply `convert-back-units` in `ifcopenshell.geom.settings()` so geometry is in real-world meters, matching the scene's grid/camera scale.
- `logarithmicDepthBuffer: true` on the renderer + adaptive near/far clipping (ported from the legacy viewer's z-fighting fix) - do not remove.

Selection/visibility (Step 2, done):

- Do not reimplement the legacy viewer's selection state machine from scratch - reuse `ifc_visibility.collect_structure_selection_ids`/`resolve_visibility_target_ids` unchanged (pure Python, no port needed) for assembly-aware expansion. The native viewer's own tree UX (checkboxes, Ctrl/Shift multi-select) does NOT need to port the legacy tree's anchor-based multi-click logic or its time-boxed echo-window - the native tree isn't lazily populated and has only one signal-emitting widget, so Qt's own `ExtendedSelection` and `blockSignals()`-guarded programmatic mutations are simpler and sufficient; see `docs/DECISIONS.md` #18 for why this deviation is deliberate, not an oversight.
- Selection/visibility state renders via `THREE.BufferGeometry.groups` + a small per-type multi-material array (`entityRanges`, index-buffer offset/length pairs from Step 1, map directly to `geometry.addGroup()`), not per-entity meshes - keeps draw-call count low. Use the single-material "fast path" (no groups) whenever nothing in a type has non-normal state; only switch a type to the heavier multi-material form when something in it is actually selected/hidden/transparent.
- Selection highlight is a **flat, solid, opaque color** (`#00d5ff`, matching the legacy viewer's `makeSelectionMaterial()` exactly) - do not tint/blend with the element's own type color, selection must look identical regardless of underlying IFC type.
- Click-to-select uses a `THREE.Raycaster` bound to `pointerdown`/`pointerup` with a movement threshold (NOT a plain `'click'` listener - `'click'` also fires at the end of every `OrbitControls` drag, causing spurious selects on every camera pan/orbit). Reuse `ViewerBridge`/`QWebChannel` from `viewer_web.py` unchanged for the JS->Python report, same pattern as the legacy viewer.
- Any synchronous Qt tree operation that can touch a large fraction of the tree (checkbox cascade, full-tree scans) must yield to the event loop periodically (`QApplication.processEvents()` every ~500 items) - an uninterrupted large-subtree operation on the real ~24,550-node model can trip Windows' `ApplicationHang` watchdog. Set explicit, fixed tree column widths (`Interactive` resize mode) - never `ResizeToContents` on a large tree, it recomputes on every row insert.
- `animate()`'s render loop is on-demand (a `needsRender` flag set by `controls`' `'change'` event), not unconditional-every-frame - and gated by a time-based circuit breaker since `OrbitControls`' damping can fail to converge to exactly zero and fire `'change'` forever after any real camera gesture, otherwise defeating the on-demand gate silently. Don't trust `'change'`'s own convergence detection for anything time-sensitive.

Live editing (Step 3, not started):

- Do not build a second, parallel IFC-mutation mechanism for live editing - reuse `IfcProcessor.modify()`/`add()`/`delete()`/`write()` and the Excel-import mutation patterns (`_set_single_value`, `_set_product_field`, `rewrite_last_list`).
- Do not diverge editing's protected-field/clear-semantics rules from `docs/EXCEL_CONTRACT.md` - extract a shared policy.
- Editing is session-of-edits-in-memory + explicit Save, not per-edit file rewrite (`IfcProcessor.write()` reconstructs the whole file).

General:

- Do not casually give up the native viewer's process isolation (a deliberate crash-safety property against IfcOpenShell/OpenCASCADE crashes) to achieve cosmetic single-window embedding.

## Do not do

- Do not turn roadmap items into MVP scope without updating the PRD feature matrix.
- Do not start detailed design work on multi-IFC, BCF, IDS validation or parameter coloring before the native viewer proves navigation/selection/editing parity - see `docs/DECISIONS.md` #14.
- Do not replace the manual STEP approach in the core cleanup pipeline (`process_ifc.py`) with IfcOpenShell - `ifcopenshell` is scoped to the native viewer only, see `docs/DECISIONS.md` #14.
- Do not hide failures in Excel import; produce a report.
- Do not make viewer startup block the whole UI.
- Do not treat blank Excel cells as destructive clears unless the Excel contract changes.

## Source of truth

- Product scope: `docs/PRD_IFC_Manager.md`.
- Technical architecture: `docs/ARCHITECTURE.md`.
- Excel roundtrip rules: `docs/EXCEL_CONTRACT.md`.
- IFC validation rules: `docs/IFC_RULES.md`.
- Regression checks: `docs/TESTING_CHECKLIST.md`.
- Historical bug notes and technical decisions: `docs/DECISIONS.md`.
