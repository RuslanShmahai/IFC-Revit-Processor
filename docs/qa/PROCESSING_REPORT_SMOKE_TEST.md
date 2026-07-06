# Processing Report Smoke Test

Manual smoke test for structured processing reports produced by the Qt processing worker.

## 1. Success Scenario

- Input IFC path: `source.ifc`
- Output IFC path: `output.ifc`
- Run the Qt app, select the input IFC, choose a valid processing script, enable the desired steps, and start processing.
- If a direct Qt launch is inconvenient, use the normal processing path that invokes `process_ifc_qt.py` and the worker that writes reports next to the output IFC.

Expected files:

- `output.ifc`
- `output.report.txt`
- `output.report.json`
- `output.report.md`

Expected JSON fields:

- `source_ifc`
- `output_ifc`
- `selected_script`
- `enabled_steps`
- `step_stats`
- `validation_messages`
- `errors`
- `total_seconds`

Expected result:

- `errors` is empty or absent from failure details.
- `step_stats` contains the step-by-step processing summary.
- `total_seconds` is present and numeric.
- The existing `.report.txt` file is still written.

## 2. Failure Scenario

Use a safe controlled failure that does not corrupt the source IFC.

Practical options:

- choose a missing or invalid processing method if the UI allows it;
- use a known invalid script selection or a controlled runtime error path in a test environment;
- keep the source IFC untouched and write output to a separate path.

Expected files:

- `output.report.txt` if possible
- `output.report.json`
- `output.report.md`

Expected JSON behavior:

- `errors` is not empty.
- `step_stats` contains any steps that completed before failure.
- `total_seconds` exists.

## 3. Manual Acceptance Checklist

- [ ] Success run creates `output.ifc`.
- [ ] Success run creates `output.report.txt`.
- [ ] Success run creates `output.report.json`.
- [ ] Success run creates `output.report.md`.
- [ ] Failure run creates `output.report.json`.
- [ ] Failure run creates `output.report.md`.
- [ ] Failure run preserves `output.report.txt` if possible.
- [ ] The JSON file parses successfully.
- [ ] The Markdown file is readable and contains the summary.
- [ ] Existing `.report.txt` behavior is preserved.

## 4. Risks / Notes

- The PySide6 worker is harder to unit-test directly than the shared helper.
- The shared `processing_report.py` helper already has pure unit tests.
- Real Qt worker behavior should still be verified manually for now.

## 5. Do Not Modify

- Python code
- viewer code
- Excel import/export scripts
- any docs other than this smoke test plan

