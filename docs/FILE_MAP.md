# FILE MAP

This document maps the real project files by responsibility.

## Main entry points

| Path | Role |
|---|---|
| `process_ifc_qt.py` | Thin Qt launcher and compatibility wrapper that re-exports the UI entrypoint. |
| `process_ifc_qt_app.py` | Main Qt desktop application implementation. Contains the primary UI, embedded viewer shell, selection sync, worker orchestration, and Excel entry points. |
| `native_viewer_app.py` | Native viewer-process entrypoint: structure tree (checkboxes, Ctrl-Shift multi-select), full-model streaming 3D geometry, click-to-select, selection/visibility (Hide/Isolate/Show All/Transparent), and IPC handling. |
| `native_geometry_stream.py` | Streaming `ifcopenshell.geom.iterator`-based full-model geometry extraction, per-IFC-type grouping, binary chunk serialization for the native viewer's JS scene. |
| `native_geometry.py` | Single-entity focus/capped preview geometry extraction (older, narrower path - used for the "focus one element" case, not the full-model load). |
| `viewer_ipc.py` | JSON-lines IPC helper and QProcess controller for the native viewer-process. |
| `process_ifc.py` | Core IFC processing engine. Reads STEP text, applies the 14-step pipeline, and writes output IFC. |
| `open_ifc_ui.bat` | Development fallback launcher for the UI. |
| `build_portable.ps1` | Portable build script. Packages the app into the portable folder. |

## Core processing

| Path | Role |
|---|---|
| `process_ifc.py` | Canonical IFC parser, mutator, and writer used by the processing pipeline. |
| `processing_report.py` | Builds structured processing payload and renders JSON/Markdown/text reports next to Output IFC. |
| `ifc_backend.py` | Snapshot and helper backend used by the viewer/tree flow to build cached IFC structure data. |
| `ifc_structure_index.py` | `IfcStructureEntry`/`IfcStructureIndex` hierarchy graph used by the structure tree and Details panel. |
| `ifc_visibility.py` | Selection/visibility id resolution helpers shared by the legacy and native viewers. |

## Shared UI modules

| Path | Role |
|---|---|
| `process_ifc_ui.py` | Shared pipeline paths, `STEP_DEFS` and script loaders reused by `process_ifc_qt_app.py`/`qt_workers.py`/`workspace_server.py`. |
| `qt_workers.py` | Background `QObject` workers (`ProcessingWorker`, `ExcelScanWorker`, `ExcelExportWorker`, `ExcelImportWorker`, `StructureIndexWorker`). |
| `main_window_steps_mixin.py` | `MainWindow` mixin: script/scenario selection and processing-step checkboxes. |
| `main_window_spatial_mixin.py` | `MainWindow` mixin: Project/Building/Site rename overrides and saved templates. |
| `main_window_visible_psets_mixin.py` | `MainWindow` mixin: the "Visible Psets in IFC" tree. |
| `main_window_excel_mixin.py` | `MainWindow` mixin: the Excel Export/Import tab. |
| `viewer_panel_details_mixin.py` | `IfcViewerPanel` mixin: Details panel (Properties/Location/Classification/Relations). |
| `viewer_panel_tree_mixin.py` | `IfcViewerPanel` mixin: IFC structure tree build/style/lazy-load. |
| `viewer_panel_bridge_mixin.py` | `IfcViewerPanel` mixin: WebEngine/QWebChannel glue, toolbar/visibility actions, JS runner. |
| `viewer_panel_selection_mixin.py` | `IfcViewerPanel` mixin: selection sync between viewer clicks, tree clicks and checkboxes. |
| `viewer_web.py` | `ViewerBridge` (QWebChannel JS<->Python bridge) and `ViewerWebPage` (console capture). |
| `workspace_server.py` | `WorkspaceFileServer`/`WORKSPACE_SERVER` singleton serving local files to the embedded WebEngine viewer. |

## Excel workflow

| Path | Role |
|---|---|
| `scripts/export_ifc_elements_to_xlsx.py` | Excel export script. Writes IFC element data, `STEP ID`, classes, grouped attributes, and Psets. |
| `scripts/import_ifc_elements_from_xlsx.py` | Excel import script. Reads reviewed XLSX values back into IFC and matches rows by `STEP ID`. |

These two are the only scripts in `scripts/` - the historical one-off per-step CLI utilities (trimble cleanup, pset normalization, spatial reassignment, etc.) were removed as unreferenced duplicates of the unified `process_ifc.py` pipeline; they remain in git history.

## Viewer runtime and bridge

| Path | Role |
|---|---|
| `process_ifc_qt_app.py` | `IfcViewerPanel._render_html`/`_render_legacy_viewer_html` substitute per-load values into `assets/viewer/legacy_viewer_template.html`'s `__TOKEN__` placeholders; Qt WebChannel bridge, selection reporting, and camera/action handlers live in the `viewer_panel_*_mixin.py` files above. |
| `native_viewer_app.py` | Native viewer-process window: structure tree, streaming 3D geometry scene, click-to-select, selection/visibility. `GeometryPreviewWidget._make_html` substitutes the initial-meshes JSON into `assets/viewer/native_viewer_template.html`. |
| `assets/viewer/legacy_viewer_template.html` | Static HTML/JS/CSS for the embedded (legacy) That Open/Fragments viewer - not a Python f-string, so it can be edited/linted like a normal web asset. |
| `assets/viewer/native_viewer_template.html` | Static HTML/JS/CSS for the native viewer's Three.js geometry preview scene. |
| `viewer_ipc.py` | JSON-lines IPC helper and `NativeViewerController` (`QProcess`) used by the host to talk to `native_viewer_app.py`. |

Any `_debug_*`, `_tmp_*`, `_rendered_*` or standalone `.html`/`.js` files that may appear in the repository root are local scratch/debug artifacts, not part of the shipped application - they are untracked and not referenced by any entry point.

## Viewer support

| Path | Role |
|---|---|
| `ifc_backend.py` | Generates IFC structure snapshots for the viewer tree and cached structure loading. |
| `.cache/ifc/` | Snapshot cache directory created at runtime. |

## Build and portable output

| Path | Role |
|---|---|
| `build_portable.ps1` | Builds the portable application package with PyInstaller. |
| `portable/REVIT-IFC Processor/REVIT-IFC Processor.exe` | Portable end-user executable. |
| `portable/REVIT-IFC Processor/` | Portable distribution folder containing the executable, scripts, assets, source/output folders, and docs. |
| `portable/REVIT-IFC Processor/scripts/` | Packaged Excel and utility scripts for the portable build. |
| `portable/REVIT-IFC Processor/_internal/` | PyInstaller runtime internals. Treat as build output. |

## Runtime folders

| Path | Role |
|---|---|
| `assets/` | Runtime UI and viewer assets. |
| `scripts/` | Excel export/import and utility scripts. |
| `source/` | Suggested folder for source IFC files. |
| `output/` | Suggested folder for processed IFC, XLSX, and reports. |
| `tests/` | Pytest suite (pipeline/report/Excel-contract/native-viewer-bridge tests); run via `pytest`. |

## Configuration and data

| Path | Role |
|---|---|
| `spatial_templates.json` | Spatial rename/template configuration used by the UI. |
| `manufacturer_catalog.json` | Manufacturer/hardware catalog data for `process_ifc.py`'s `apply_catalog()` step (see `docs/DECISIONS.md` #19). Optional-load-with-fallback, same convention as `spatial_templates.json`. |
| `pyproject.toml` | Project metadata, dependencies, entry points (`revit-ifc-processor`, `revit-ifc-native-viewer`), pytest config. |

## Documentation

| Path | Role |
|---|---|
| `README.md` | Quick project entry. |
| `CLAUDE.md` | Operational rules for AI/dev-agent work. |
| `docs/CODEX_BOOTSTRAP.md` | First-read guide for Codex sessions. |
| `docs/TASKS.md` | Current work priorities. |
| `docs/PRD_IFC_Manager.md` | Product requirements and MVP scope. |
| `docs/ARCHITECTURE.md` | Technical architecture and data flow. |
| `docs/EXCEL_CONTRACT.md` | Excel export/import contract. |
| `docs/IFC_RULES.md` | IFC validation and data quality rules. |
| `docs/TESTING_CHECKLIST.md` | Regression and release checklist. |
| `docs/DECISIONS.md` | Technical decisions and bug notes. |
| `docs/DEV_SETUP.md` | Local development setup and commands. |
| `docs/RUNBOOK.md` | Manual workflow execution steps. |
| `docs/SAMPLE_DATA.md` | Test IFC/XLSX data expectations. |
| `docs/audit/ARCHITECTURE_AUDIT.md` | Verified architecture, coupling, ownership, and migration findings. |
| `docs/audit/SOURCE_OF_TRUTH_AUDIT.md` | IFC representation and ownership trace. |
| `docs/audit/DOC_DRIFT_AUDIT.md` | Documentation-to-implementation comparison. |
| `docs/audit/EXCEL_ROUND_TRIP_AUDIT.md` | Excel identity, type preservation, preflight, and atomicity findings. |
| `docs/audit/IFC_DATA_PRESERVATION_AUDIT.md` | Confirmed and potential IFC data-loss paths. |
| `docs/audit/VALIDATION_ENGINE_AUDIT.md` | Current validation limits and minimum target model. |
| `docs/audit/IFC_TEST_STRATEGY.md` | Risk-based fixtures, invariants, and regression backlog. |
| `docs/audit/LARGE_IFC_PERFORMANCE_AUDIT.md` | Large-model benchmark plan, budgets, and optimization order. |

## Change guidance

| If editing... | Also check... |
|---|---|
| `process_ifc_qt_app.py` viewer or UI logic | `docs/DECISIONS.md`, `docs/ARCHITECTURE.md` |
| `process_ifc.py` pipeline logic | `docs/ARCHITECTURE.md`, `docs/PRD_IFC_Manager.md` |
| Excel scripts | `docs/EXCEL_CONTRACT.md`, `docs/DECISIONS.md` |
| Pset filtering / validation | `docs/IFC_RULES.md`, `docs/ARCHITECTURE.md` |
| Portable build | `docs/DEV_SETUP.md`, `docs/TESTING_CHECKLIST.md` |
| Product scope | `docs/PRD_IFC_Manager.md`, `docs/TASKS.md` |
