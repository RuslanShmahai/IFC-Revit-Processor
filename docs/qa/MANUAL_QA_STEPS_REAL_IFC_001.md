# Manual QA Steps - Real IFC 001

Use this checklist to validate the first processed production IFC in the app viewer and Trimble Connect.

## Paths

- Source IFC: `D:\CODEX-IFC\source\Кіпр 1_КР_Р_190626.ifc`
- Processed IFC: `D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.ifc`
- Report JSON: `D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.report.json`

## 1. Before Starting

- Confirm the processed IFC exists.
- Confirm the report JSON exists and `errors` is empty.
- Confirm the app launches.

## 2. App Viewer Checks

- Open the processed IFC.
- Wait for the viewer to load.
- Confirm geometry is visible.
- Confirm the structure tree loads.
- Click several elements.
- Confirm the Details panel updates.
- Confirm Pset properties are visible if available.
- Test tree-to-viewer selection.
- Test viewer-to-tree selection.

## 3. Spatial Checks

- Inspect Project / Site / Building / Storeys.
- Check for suspicious storey names.
- Confirm elements are not all dumped into one wrong storey.

## 4. Trimble Connect Checks

- Upload/open the processed IFC.
- Confirm geometry is visible.
- Inspect the model tree / spatial hierarchy.
- Inspect properties / Psets on several elements.
- Note any import or open errors.

## 5. How to Record Results

- Update or copy `REAL_IFC_VALIDATION_RESULT_001_VIEWER_QA.md`.
- Replace `VERIFY` with `PASS` or `FAIL` only for checks actually performed.
- Keep `VERIFY` for unperformed checks.
- Set the final Result to `PASS`, `PASS WITH ISSUES`, `FAIL`, or `BLOCKED`.

## 6. Stop Conditions

- App crashes.
- Viewer white screen.
- Structure tree never loads.
- Trimble Connect cannot open the IFC.
- Geometry is missing or obviously corrupted.

