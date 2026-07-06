# Processing Report Smoke Result

- Sample IFC path: D:\CODEX-IFC\output\_codex_import_smoke2\mini.ifc
- Output IFC path: D:\CODEX-IFC\output\_codex_smoke_pipeline\mini_processed.ifc
- Command/workflow used: direct `ProcessingWorker.run()` invocation via `process_ifc_qt.py` with `process_ifc.py` as the selected script

## Created Files
- `D:\CODEX-IFC\output\_codex_smoke_pipeline\mini_processed.ifc`
- `D:\CODEX-IFC\output\_codex_smoke_pipeline\mini_processed.report.txt`
- `D:\CODEX-IFC\output\_codex_smoke_pipeline\mini_processed.report.json`
- `D:\CODEX-IFC\output\_codex_smoke_pipeline\mini_processed.report.md`
- `D:\CODEX-IFC\PROCESSING_REPORT_SMOKE_RESULT.md`

- Output IFC exists: True
- Report TXT exists: True
- Report JSON exists: True
- Report MD exists: True

## JSON Fields Check
- source_ifc: True
- output_ifc: True
- selected_script: True
- enabled_steps: True
- step_stats: True
- validation_messages: True
- errors: True
- total_seconds: True

- errors empty on success: True
- selected_script: D:\CODEX-IFC\process_ifc.py
- enabled_steps count: 16
- step_stats count: 16
- total_seconds: 0.07690220000222325

## Notes
- This smoke test used a small real IFC fixture already present in the repository.
- Pytest was not run as part of this smoke test.

## Conclusion

PASS - the configured IFC processing pipeline produced the expected IFC output and structured reports, and the JSON payload contained the required fields with an empty `errors` list.
