# Real IFC Validation Result 001 - Assembly Tree QA

## 1. Input / Output Files

- Source IFC path: `D:\CODEX-IFC\source\Кіпр 1_КР_Р_190626.ifc`
- Processed IFC path: `D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.ifc`
- Report JSON path: `D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.report.json`
- Report MD path: `D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.report.md`
- Report TXT path: `D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.report.txt`

## 2. Report Recap

- errors list from JSON: `[]`
- enabled_steps count: `16`
- step_stats count: `16`
- validation_messages count: `14`
- total_seconds: `59.08184350000374`

## 3. Assembly Tree Checks

- App launches: VERIFY
- Processed IFC opens in embedded viewer: VERIFY
- Structure tree loads: VERIFY
- Spatial hierarchy readable:
  - Project: VERIFY
  - Site: VERIFY
  - Building: VERIFY
  - Storey: VERIFY
- Storey shows an Assemblies group when assemblies exist: VERIFY
- Assembly rows are expandable: VERIFY
- Assembly expands to real child elements: VERIFY
- Clicking an Assembly selects/highlights all child elements: VERIFY
- Clicking a child element selects/highlights only that child: VERIFY
- Details panel updates for Assembly: VERIFY
- Details panel updates for child element: VERIFY
- Double-click Assembly zooms to all child elements if possible: VERIFY
- Double-click child element zooms to that child if possible: VERIFY
- Checkbox on Assembly adds child elements to multi-selection basket: VERIFY
- Checkbox behavior does not overwrite active Details row: VERIFY

## 4. Result

- Result: BLOCKED
- Blocker list: Manual viewer QA for assembly selection/zoom behavior was not performed in this record.
- Non-blocking issues: None recorded in the structured processing report; the missing piece is live app verification.
- Next action: open the processed IFC in the app viewer and validate assembly selection, expand/collapse, zoom, and checkbox behavior against the visible UI.

## 5. Notes

- No results are invented.
- Unperformed checks are marked `VERIFY`.
- This file records the intended assembly-tree QA pass for the first real production IFC, but it is not a live confirmation yet.

