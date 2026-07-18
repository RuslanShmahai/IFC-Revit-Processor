# Audit Index

These reports record repository investigations and do not mean that the recommended fixes are implemented.

| Report | Main question |
|---|---|
| `ARCHITECTURE_AUDIT.md` | How is the application actually structured? |
| `SOURCE_OF_TRUTH_AUDIT.md` | Which IFC representation owns data and mutations? |
| `DOC_DRIFT_AUDIT.md` | Where did documentation disagree with implementation? |
| `EXCEL_ROUND_TRIP_AUDIT.md` | Can IFC -> Excel -> IFC preserve identity and semantics? |
| `IFC_DATA_PRESERVATION_AUDIT.md` | Where can IFC information be silently removed or changed? |
| `VALIDATION_ENGINE_AUDIT.md` | What does current validation prove, and what is missing? |
| `IFC_TEST_STRATEGY.md` | Which fixtures and tests protect the highest risks? |
| `LARGE_IFC_PERFORMANCE_AUDIT.md` | How should 100k/500k/1M-element capacity be measured? |
| `VIEWER_7_10_ROADMAP.md` | Which one-pass sprints raise the viewer stack to 7/10+? |

## Current priority

1. Protect IFC type and material relationships from unconditional deletion.
2. Preserve IFC value types during Excel import.
3. Detect old-workbook/source conflicts and validate the workbook before mutation.
4. Make Output IFC writing atomic.
5. Add IFC2x3/IFC4 preservation fixtures before broader refactoring.
