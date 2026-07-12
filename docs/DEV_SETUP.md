# DEVELOPMENT SETUP

This document describes how to run and build the project locally.

## Environment

Recommended environment:

- Windows.
- Python 3.x.
- PowerShell.
- PySide6 / Qt.
- PyInstaller for portable builds.

The project is designed as a desktop workflow, not a cloud service.

## Install dependencies

Install the project in editable mode with dev extras:

```powershell
python -m pip install -e .[dev]
```

## Run the Qt desktop UI

```powershell
python process_ifc_qt.py
```

This is the main application entry point.

## Run the native viewer standalone

```powershell
python native_viewer_app.py --path "path\to\model.ifc"
```

Useful for debugging the native viewer in isolation (outside the host app's `QProcess` management) - any Python traceback or native crash shows directly in this terminal. Add `--ipc` to also accept JSON-lines commands on stdin, matching how the host actually drives it.

`process_ifc_ui.py` is not a standalone entry point - it only holds shared pipeline paths, `STEP_DEFS` and script loaders imported by `process_ifc_qt_app.py`/`qt_workers.py`/`workspace_server.py`. The legacy Tkinter UI it used to host was removed; see `docs/DECISIONS.md` and git history (commit `477d2f7`) if you need the old version.

## Run the core processor

```powershell
python process_ifc.py
```

Use this for pipeline-level debugging when UI is not required.

## Run Excel export

```powershell
python scripts/export_ifc_elements_to_xlsx.py
```

Follow `docs/EXCEL_CONTRACT.md` when modifying export behavior.

## Run Excel import

```powershell
python scripts/import_ifc_elements_from_xlsx.py
```

Import must match rows by STEP ID and must not rely on sheet index or row index.

## Build portable app

From repository root:

```powershell
.\build_portable.ps1 -Clean
```

Expected output:

```text
portable/REVIT-IFC Processor/
```

The portable folder should include:

- executable;
- runtime assets;
- scripts;
- source/output folders;
- required JSON/config files;
- documentation useful for support/debugging.

## Launch portable app

```powershell
portable\REVIT-IFC Processor\REVIT-IFC Processor.exe
```

## Development safety checks

Before committing or packaging:

1. Launch the Qt UI.
2. Select a valid Source IFC.
3. Confirm Run is disabled until Source IFC exists.
4. Process one small IFC.
5. Export XLSX.
6. Import a modified XLSX.
7. Load model in viewer.
8. Click element in viewer and tree.
9. Confirm selection does not reset after 1 second.
10. Build portable with `-Clean`.

See also:

- `docs/RUNBOOK.md`
- `docs/TESTING_CHECKLIST.md`
