# Real IFC Validation Result 001 - Viewer QA

## 1. Input / Output Files
- Source IFC path: D:\CODEX-IFC\source\Кіпр 1_КР_Р_190626.ifc
- Processed IFC path: D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.ifc
- Report JSON path: D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.report.json
- Report MD path: D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.report.md
- Report TXT path: D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.report.txt

## 2. Report Recap
- errors list from JSON: []
- enabled_steps count: 16
- step_stats count: 16
- validation_messages count: 14
- total_seconds: 59.08184350000374

## 3. Viewer Checks
- App viewer opens processed IFC: VERIFY
- Structure tree loads: VERIFY
- Element selection works: VERIFY
- Details panel updates: VERIFY
- Pset properties visible: VERIFY
- Geometry usable: VERIFY

## 4. Spatial Checks
- Project readable: VERIFY
- Site readable: VERIFY
- Building readable: VERIFY
- Storeys readable: VERIFY
- Elements assigned to expected storeys: VERIFY
- Any missing/unexpected storey names: VERIFY

## 5. Pset / Filter Checks
- Unwanted IFCGROUP removed or still present: VERIFY
- IFCRELASSIGNSTOGROUP removed or still present: VERIFY
- Required Psets remain: VERIFY
- Unwanted Psets removed: VERIFY
- Any unexpected empty properties: VERIFY

## 6. Trimble Connect Checks
- Upload/open result: VERIFY
- Spatial tree readable: VERIFY
- Geometry visible: VERIFY
- Psets visible as expected: VERIFY

## 7. Result
- Result: BLOCKED
- Blocker list: Manual viewer and Trimble Connect QA were not performed in this follow-up run.
- Non-blocking issues: Only the structured report JSON was inspected; viewer and spatial QA remain unverified.
- Next action: open the processed IFC in the app viewer, verify spatial hierarchy and selection behavior, then repeat a Trimble Connect check and update this result file with real PASS/FAIL outcomes.

## 8. Notes
- No results are invented; unperformed checks are marked VERIFY.
- If Trimble Connect was not opened, it remains VERIFY by rule.
- Only the report JSON was inspected for this follow-up record.
