# RUNBOOK

This document describes manual workflows for running and checking the application.

## Scenario 1 - Process a single IFC

Goal: verify the core Source IFC -> Output IFC workflow.

Steps:

1. Launch the Qt application:

   ```powershell
   python process_ifc_qt.py
   ```

2. Select Source IFC.
3. Confirm Output IFC path is suggested automatically.
4. Confirm Source IFC and Output IFC are not the same path.
5. Keep all 14 processing steps enabled for smoke test.
6. Run processing.
7. Confirm progress reaches 100%.
8. Confirm log contains no traceback.
9. Confirm Output IFC file exists.
10. Confirm report exists next to Output IFC if report generation is implemented.

Expected result:

- UI remains responsive.
- Output IFC is created.
- User receives clear success/failure feedback.

## Scenario 2 - Spatial structure check

Goal: verify Project / Site / Building / Storey behavior.

Steps:

1. Select a model with known levels/storeys.
2. Run reassignment by `Level`.
3. Inspect output structure.
4. Run reassignment by `IfcSpatialContainer.Level`.
5. Compare behavior.
6. Test manual rename for Project / Building / Site.
7. Leave rename fields empty and confirm automatic fallback still works.

Expected result:

- Elements are assigned to correct storeys where source data is available.
- Empty rename overrides do not erase spatial names incorrectly.

## Scenario 3 - Pset visibility workflow

Goal: verify visible Pset/parameter filtering.

Steps:

1. Select Source IFC.
2. Scan visible Psets.
3. Expand Pset tree.
4. Use All.
5. Use None.
6. Try disabling critical Psets.
7. Select individual parameters inside a Pset.
8. Run processing.
9. Inspect output IFC and viewer Properties.

Expected result:

- Pset tree shows groups and parameters.
- Critical Psets cannot be disabled if they are required by pipeline.
- Output contains only selected visible Pset data where applicable.

## Scenario 4 - Excel export

Goal: verify XLSX output contract.

Steps:

1. Select Source or processed IFC.
2. Open Excel Export/Import tab.
3. Set Output XLSX.
4. Run Export XLSX.
5. Open generated workbook.
6. Check required columns:
   - STEP ID
   - IFC Class
   - GlobalId if available
   - Name
   - ObjectType
   - Tag
7. Check editable columns are visually marked if implemented.
8. Check one row per exported element.

Expected result:

- XLSX follows `docs/EXCEL_CONTRACT.md`.
- STEP ID is stable and not empty for exported rows.

## Scenario 5 - Excel import

Goal: verify safe roundtrip.

Steps:

1. Export XLSX.
2. Copy Output XLSX to Input XLSX using UI button.
3. Edit a small number of editable cells.
4. Leave some editable cells blank.
5. Use `<CLEAR>` in one editable cell to confirm explicit clear behavior.
6. Do not change STEP ID.
7. Run Import XLSX.
8. Review import report.
9. Inspect output IFC.

Expected result:

- Rows are matched by STEP ID.
- Blank cells do not erase existing IFC values.
- `<CLEAR>` explicitly clears a value.
- Read-only fields are not overwritten.
- Report lists updated/skipped/failed values.

## Scenario 6 - Viewer selection

Goal: verify viewer/tree/properties sync.

Steps:

1. Load IFC in Viewer tab.
2. Wait for structure tree background loading.
3. Click an element in 3D viewer.
4. Confirm corresponding tree row/details update.
5. Wait at least 2 seconds.
6. Confirm selection highlight does not disappear.
7. Click a regular element in tree.
8. Confirm viewer selection updates.
9. Use checkbox multi-selection.
10. Confirm active row/details do not jump unexpectedly.
11. Double-click a row to zoom to selection.
12. Confirm Psets appear in Properties if available.

Expected result:

- No feedback loop.
- Selection highlight remains stable.
- Properties include Pset data via relations indexer.

## Scenario 7 - Portable build smoke test

Goal: verify distributable package.

Steps:

1. Run:

   ```powershell
   .\build_portable.ps1 -Clean
   ```

2. Open:

   ```powershell
   portable\REVIT-IFC Processor\REVIT-IFC Processor.exe
   ```

3. Process a small IFC.
4. Export XLSX.
5. Load viewer.

Expected result:

- Portable app launches without missing assets/scripts.
- Main workflows work outside dev environment.
