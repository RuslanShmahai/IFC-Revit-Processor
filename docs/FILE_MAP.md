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
| `ifc_backend.py` | Snapshot and helper backend used by the viewer/tree flow to build cached IFC structure data. |
| `process_ifc_run.py` | Legacy duplicate of the pipeline entry point. Keep only if a thin compatibility alias is still needed. |

## Legacy UI

| Path | Role |
|---|---|
| `process_ifc_ui.py` | Shared pipeline paths, `STEP_DEFS` and script loaders reused by `process_ifc_qt_app.py`/`qt_workers.py`/`workspace_server.py`. The legacy Tkinter UI it used to host was removed as dead code; the pre-cleanup version is preserved in git history (commit `477d2f7`). |
| `process_ifc_v5.py` | Historical pipeline variant. Treat as legacy/reference only. |
| `process_ifc_v6.py` | Historical pipeline variant. Treat as legacy/reference only. |

## Excel workflow

| Path | Role |
|---|---|
| `scripts/export_ifc_elements_to_xlsx.py` | Excel export script. Writes IFC element data, `STEP ID`, classes, grouped attributes, and Psets. |
| `scripts/import_ifc_elements_from_xlsx.py` | Excel import script. Reads reviewed XLSX values back into IFC and matches rows by `STEP ID`. |

## Viewer runtime and bridge

| Path | Role |
|---|---|
| `process_ifc_qt_app.py` | Hosts the embedded viewer HTML/JS, Qt WebChannel bridge, selection reporting, and camera/action handlers. |
| `_viewer_module.js` | Viewer runtime module asset used by the embedded viewer. |
| `_viewer_script.js` | Viewer runtime script asset used by the embedded viewer. |
| `_rendered_viewer.html` | Rendered viewer HTML artifact used for inspection/debugging. |
| `CODEX-IFC UI standalone.html` | Standalone viewer/UI HTML artifact for local inspection. |
| `CODEX-IFC UI.dc.html` | Additional rendered UI/HTML artifact for local inspection. |
| `_tmp_viewer_test.html` | Temporary viewer test artifact. |
| `_debug_viewer_render.html` | Debug render artifact for viewer inspection. |
| `_debug_viewer_module_check.js` | Debug script for viewer module checks. |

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

## Configuration and data

| Path | Role |
|---|---|
| `spatial_templates.json` | Spatial rename/template configuration used by the UI. |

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

## Change guidance

| If editing... | Also check... |
|---|---|
| `process_ifc_qt_app.py` viewer or UI logic | `docs/DECISIONS.md`, `docs/ARCHITECTURE.md` |
| `process_ifc.py` pipeline logic | `docs/ARCHITECTURE.md`, `docs/PRD_IFC_Manager.md` |
| Excel scripts | `docs/EXCEL_CONTRACT.md`, `docs/DECISIONS.md` |
| Pset filtering / validation | `docs/IFC_RULES.md`, `docs/ARCHITECTURE.md` |
| Portable build | `docs/DEV_SETUP.md`, `docs/TESTING_CHECKLIST.md` |
| Product scope | `docs/PRD_IFC_Manager.md`, `docs/TASKS.md` |
