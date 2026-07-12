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
- `ifcopenshell` (>=0.8.5) is now an approved dependency, scoped specifically to the native viewer's geometry/editing code path (`native_viewer_app.py`, `native_geometry.py`, `viewer_ipc.py`) - not a replacement for the pipeline's STEP parsing.
- Local Excel export/import scripts.
- Two 3D viewer implementations during the transition: the embedded That Open / Fragments viewer (legacy, being phased out) and the native IfcOpenShell-based viewer process (target, see `docs/DECISIONS.md` #14).

## Current development focus

1. Stabilize the desktop UI.
2. Keep the 14-step processing pipeline predictable.
3. Strengthen Pset and parameter visibility controls.
4. Stabilize Excel export/import around STEP ID and blank-cell semantics.
5. Build out the native viewer: full-model geometry loading at scale, then selection/visibility parity with the legacy viewer, then live editing (attributes/Psets, structural relationships) - see `docs/DECISIONS.md` #14 for the phased plan.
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

## Native viewer rules (see `docs/DECISIONS.md` #14 for the full decision record)

- Do not reimplement the legacy viewer's selection state machine from scratch for the native viewer - port the renderer-agnostic Python logic (echo-window feedback-loop protection, active-row/checkbox-basket separation, Ctrl/Shift multi-select, assembly-aware expansion) via a shared module.
- Do not build a second, parallel IFC-mutation mechanism for live editing - reuse `IfcProcessor.modify()`/`add()`/`delete()`/`write()` and the Excel-import mutation patterns (`_set_single_value`, `_set_product_field`, `rewrite_last_list`).
- Do not diverge editing's protected-field/clear-semantics rules from `docs/EXCEL_CONTRACT.md` - extract a shared policy.
- Editing is session-of-edits-in-memory + explicit Save, not per-edit file rewrite (`IfcProcessor.write()` reconstructs the whole file).
- Full-model geometry loading (not a capped preview) is required; validate throughput/memory with a real large model (~388 MB / ~3.6M entities) before committing to a streaming architecture.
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
