# REVIT-IFC Processor

**IFC cleanup before coordination.**

REVIT-IFC Processor is a desktop tool for BIM coordinators who need to clean, normalize and validate IFC files exported from Revit before they are uploaded to Trimble Connect or used in an openBIM coordination workflow.

The product is not positioned as another generic IFC viewer. The viewer is the validation layer. The core value is preparing messy Revit IFC exports into clean, readable and usable BIM data.

## Primary workflow

```text
Revit IFC export
  -> cleanup and normalization
  -> spatial structure correction
  -> Pset / parameter filtering
  -> Excel data review and safe import
  -> visual validation in embedded viewer
  -> Trimble Connect-ready IFC
```

## Main capabilities

- Manual IFC STEP processing in the core cleanup pipeline; the native geometry viewer uses IfcOpenShell.
- Reassignment of elements to the correct building storeys.
- Renaming of Project / Site / Building spatial elements.
- Removal of noisy groups, redundant relations, unwanted Psets and unwanted parameters.
- Normalization of common fields such as ObjectType, Pset_Common and Manufacturer Information.
- Excel export/import for controlled BIM data editing.
- Native viewer-process with full-model streaming 3D geometry, click-to-select, and selection/visibility (Hide/Isolate/Show All/Transparent) for visual validation, plus legacy embedded fallback.
- IFC structure tree with selection sync, checkbox multi-selection, and properties panel.
- Portable desktop build for end users.

## Current data-safety limits

- Excel import is safe for the documented blank/no-change and `<CLEAR>` behavior, but edited Pset values are not yet guaranteed to preserve boolean, numeric, enumeration, identifier, or measure types. Use reviewed copies of important IFC files.
- The optional `Destructive Trimble cleanup` step (11.5) physically removes IFC type, material-association, and presentation-layer relationships. It is a destructive Trimble-oriented policy, not a display-only hide operation: it is OFF by default, excluded from bulk "select all", requires an explicit per-run opt-in, and the processing report lists the exact relation counts it removed (see docs/DECISIONS.md #20).
- Current validation checks project cleanup rules. It is not a complete IFC schema or certification validator.

See [`docs/audit/`](docs/audit/) for the supporting audits and remediation order.

## Current MVP scope

The MVP scope is defined in [`docs/MVP_SCOPE.md`](docs/MVP_SCOPE.md).

New features must not be added to MVP without an explicit product decision.

Current MVP status artifacts:

- [`reports/IFC_Manager_MVP_Status.xlsx`](reports/IFC_Manager_MVP_Status.xlsx) - product-owner workbook with current status, blockers, roadmap, and release checklist.
- [`reports/IFC_Manager_MVP_Status_Summary.md`](reports/IFC_Manager_MVP_Status_Summary.md) - short non-technical summary of MVP readiness and next steps.

## Target users

Primary:

- BIM coordinators working with Revit IFC exports and Trimble Connect.

Secondary:

- BIM managers maintaining project data rules.
- BIM modelers preparing IFC deliverables.
- BIM outsourcing teams performing model QA before delivery.

## Repository entry points

- `process_ifc_qt.py` - main Qt desktop UI.
- `revit-ifc-native-viewer` - native viewer-process CLI entrypoint.
- `process_ifc.py` - core IFC processing pipeline.
- `process_ifc_ui.py` - shared pipeline paths, `STEP_DEFS` and script loaders.
- `scripts/export_ifc_elements_to_xlsx.py` - Excel export.
- `scripts/import_ifc_elements_from_xlsx.py` - Excel import.
- `open_ifc_ui.bat` - development fallback launcher.
- `portable/REVIT-IFC Processor/REVIT-IFC Processor.exe` - portable end-user launcher.

## Launch

Portable app:

```text
portable/REVIT-IFC Processor/REVIT-IFC Processor.exe
```

Development fallback:

```text
open_ifc_ui.bat
```

## Portable build

Run from repository root:

```powershell
build_portable.ps1 -Clean
```

The build assembles the EXE, runtime assets, scripts, `source/` and `output/`, `spatial_templates.json`, and documentation. It also writes a `README.txt` into the portable folder.

## Documentation map

- [`docs/ROADMAP.md`](docs/ROADMAP.md) - single project-wide roadmap (all phases, current status).
- [`docs/PRD_IFC_Manager.md`](docs/PRD_IFC_Manager.md) - what the product builds and why.
- [`docs/MVP_SCOPE.md`](docs/MVP_SCOPE.md) - frozen MVP definition and change-control rule.
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) - how the product is structured technically.
- [`CLAUDE.md`](CLAUDE.md) - how an AI/dev agent should work without breaking the project.
- [`docs/EXCEL_CONTRACT.md`](docs/EXCEL_CONTRACT.md) - safe Excel export/import rules.
- [`docs/IFC_RULES.md`](docs/IFC_RULES.md) - what counts as correct IFC for this product.
- [`docs/TESTING_CHECKLIST.md`](docs/TESTING_CHECKLIST.md) - release and regression checks.
- [`docs/DECISIONS.md`](docs/DECISIONS.md) - why important technical decisions were made.
- [`reports/IFC_Manager_MVP_Status.xlsx`](reports/IFC_Manager_MVP_Status.xlsx) - current MVP status workbook.
- [`reports/IFC_Manager_MVP_Status_Summary.md`](reports/IFC_Manager_MVP_Status_Summary.md) - current non-technical MVP summary.
