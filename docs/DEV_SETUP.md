# DEVELOPMENT SETUP

This document describes how to run and build the project locally.

## Environment

Recommended environment:

- Windows.
- Python 3.x.
- PowerShell.
- PySide6 / Qt.
- openpyxl.
- PyInstaller for portable builds.

The project is designed as a desktop workflow, not a cloud service.

## Install dependencies

If the repository has `requirements.txt`, use:

```powershell
python -m pip install -r requirements.txt
```

If there is no requirements file, install the known core dependencies:

```powershell
python -m pip install PySide6 openpyxl pyinstaller
```

## Run the Qt desktop UI

```powershell
python process_ifc_qt.py
```

This is the main application entry point.

## Run the legacy UI

```powershell
python process_ifc_ui.py
```

Use this only as fallback or when investigating shared legacy step definitions.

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
