# REVIT-IFC Processor - Agent Context

> Communication language: Russian. Technical terms in English are acceptable.

This file is for AI/dev-agent work only. It should contain operational context, critical rules and current project focus. Product requirements live in `docs/PRD_IFC_Manager.md`; architecture lives in `docs/ARCHITECTURE.md`.

## Product position

REVIT-IFC Processor is an IFC cleanup before coordination tool.

Primary workflow:

```text
Revit IFC -> cleanup -> validation -> Trimble Connect-ready IFC
```

The product should not be treated as a generic viewer. The viewer exists to validate the processed model.

## Working folder

```text
D:\CODEX-IFC\
```

## Main entry points

- `process_ifc_qt.py` - main Qt desktop UI.
- `process_ifc.py` - core IFC processing pipeline.
- `process_ifc_ui.py` - shared pipeline paths, `STEP_DEFS` and script loaders reused by `process_ifc_qt.py`/`qt_workers.py`/`workspace_server.py`. The legacy tkinter UI it used to host was removed as dead code; the pre-cleanup version is preserved in git history (commit `477d2f7`).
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
- Manual IFC STEP parsing; no IfcOpenShell in the current architecture.
- Local Excel export/import scripts.
- Embedded That Open / Fragments viewer.

## Current development focus

1. Stabilize the desktop UI.
2. Keep the 14-step processing pipeline predictable.
3. Strengthen Pset and parameter visibility controls.
4. Stabilize Excel export/import around STEP ID and blank-cell semantics.
5. Keep the embedded viewer usable as a validation workspace.
6. Preserve Trimble Connect compatibility.
7. Keep BCF, multi-IFC and parameter coloring as later layers until viewer foundation is stable.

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

## Do not do

- Do not turn roadmap items into MVP scope without updating the PRD feature matrix.
- Do not mix multi-IFC, BCF and parameter coloring into the core stabilization work.
- Do not replace the manual STEP approach with IfcOpenShell unless the architecture is formally changed.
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
