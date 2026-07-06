# Real IFC Validation Template

Use this template to validate one real production IFC model with the configured processing pipeline.

## 1. Model Info

- Project / model name:
- Source IFC path:
- Output IFC path:
- IFC schema if known:
- File size:
- Discipline / model type:
- Revit / exporter version if known:

## 2. Processing Setup

- Selected script:
- Enabled processing steps:
- Disabled processing steps:
- Pset visibility settings:
- Spatial source used:
  - `Level`
  - `IfcSpatialContainer.Level`
- Manual Project override:
- Manual Site override:
- Manual Building override:

## 3. Expected Output Files

- `output.ifc`
- `output.report.txt`
- `output.report.json`
- `output.report.md`

## 4. Report Checks

- JSON parses successfully:
- `errors` list:
- `enabled_steps` count:
- `step_stats` count:
- `validation_messages`:
- `total_seconds`:
- Warnings / issues:

## 5. IFC Content Checks

- Opens in viewer:
- Opens in Trimble Connect:
- Spatial hierarchy is readable:
- Storeys are correct:
- Elements are assigned to expected storeys:
- Unwanted `IFCGROUP` / `IFCRELASSIGNSTOGROUP` removed:
- Required Psets remain:
- Unwanted Psets removed:
- Geometry remains usable:

## 6. Excel Roundtrip Optional Checks

- Export XLSX works:
- `STEP ID` exists:
- Editable columns are present:
- Import edited test value works:
- Blank cells preserve values:

## 7. Result

- Result:
  - `PASS`
  - `FAIL`
  - `PASS WITH ISSUES`
- Blocker list:
- Non-blocking issues:
- Next action:

## 8. Notes

- This is a template only.
- Do not invent results.
- Fill in only after validating a real production IFC model.

