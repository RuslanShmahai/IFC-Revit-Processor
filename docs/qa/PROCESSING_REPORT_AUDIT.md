# Processing Report Audit

## Scope

Checked current processing pipeline reporting in:

- `D:\CODEX-IFC\process_ifc.py`
- `D:\CODEX-IFC\process_ifc_ui.py`
- `D:\CODEX-IFC\process_ifc_qt.py`
- `D:\CODEX-IFC\docs\ARCHITECTURE.md`
- `D:\CODEX-IFC\docs\TASKS.md`
- `D:\CODEX-IFC\docs\TESTING_CHECKLIST.md`

## Findings

### Where the processing steps are executed

The 14-step pipeline is executed in two UI entry paths and one CLI entry path:

- `process_ifc.py` executes the pipeline in `main()` by iterating a `steps` list and calling each processor method.
- `process_ifc_ui.py` executes selected methods in `IfcUi._run_worker()`.
- `process_ifc_qt.py` executes selected methods in `ProcessingWorker.run()`.

The actual code currently runs more than the legacy 14 named steps:

- the CLI pipeline list in `process_ifc.py` includes 16 actions, because it also contains `5.5`, `5.6`, `5.7`, `5.8`, and `11.5`.
- the UI workers run whatever methods are selected from `STEP_DEFS`.

### Whether each step currently returns counts/stats

Most processing methods in `process_ifc.py` return `dict[str, int]` stats.

Current pattern:

- processing methods return a dictionary of counts;
- UI workers log each key/value pair from those dicts;
- `validate()` returns `list[str]`, not counts;
- `write()` returns `None`.

So:

- yes, the processing steps are already stats-oriented;
- no, there is not yet a unified report object shared by all steps.

### Existing report/log output

There is already a human-readable report, but it is only text:

- `process_ifc_ui.py` writes `output.with_suffix(".report.txt")`
- `process_ifc_qt.py` writes `output.with_suffix(".report.txt")`

Both workers build the report from log lines collected during the run.

Important limitations:

- the report is plain text only;
- it is worker-generated, not core-engine generated;
- it does not persist a structured summary of step stats for downstream tooling.

### What minimal processing report can be added without refactoring

The smallest safe improvement is to keep the current text report and add structured output in the worker layer.

Recommended minimum:

- collect the existing per-step stats dicts;
- collect validation lines;
- store core metadata:
  - source IFC path
  - output IFC path
  - selected script
  - enabled steps
  - runtime timings if available
- write two extra files next to `Output IFC`:
  - `<output_stem>.report.json`
  - `<output_stem>.report.md`

This avoids refactoring the processing engine and reuses the current worker log flow.

### Where the report should be written

The report should be written next to `Output IFC`, using the same stem as the output file.

Recommended paths:

- `output.with_suffix(".report.json")`
- `output.with_suffix(".report.md")`

Keeping the existing `.report.txt` is reasonable for backward compatibility.

## Recommended minimal implementation plan

1. Keep the current `.report.txt` worker output unchanged.
2. In `process_ifc_qt.py` and `process_ifc_ui.py`, add a small report payload collector around the existing step loop.
3. Capture:
   - source, output, script
   - enabled steps
   - per-step stats dicts
   - validation lines
   - write timing and total timing
4. Serialize the payload to JSON next to `Output IFC`.
5. Render a short Markdown summary next to `Output IFC`.
6. Leave `process_ifc.py` untouched for now unless a shared helper becomes necessary later.

## Tests that can cover it

Minimal tests should be small and deterministic.

### Good test targets

- A pure helper test for report serialization:
  - input: synthetic stats dicts and validation lines
  - output: JSON/MD text structure
- A worker-level integration test:
  - use a tiny IFC fixture
  - run a very small subset of steps
  - assert report files are created next to output
  - assert JSON contains the source/output paths and per-step stats

### Assertions worth covering

- report files exist next to the output IFC;
- JSON contains:
  - source path
  - output path
  - step stats
  - validation lines
- Markdown contains a readable summary;
- existing `.report.txt` behavior still works if kept.

## Risks

- The current pipeline list in code is not exactly the same as the legacy “14-step” wording in docs.
- Report generation in the UI worker duplicates logic in two places today.
- If the structured report is added only in one worker, the CLI/UI behavior may drift.
- A richer report object in `process_ifc.py` would be cleaner, but that would be a larger refactor than requested.

## Bottom line

The pipeline already emits per-step counts and a text report.
The smallest safe upgrade is to add JSON/Markdown report files in the worker layer, next to the output IFC, while keeping the existing text report for compatibility.
