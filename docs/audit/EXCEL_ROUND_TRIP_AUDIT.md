# IFC <-> Excel Round-Trip Audit

## Scope and invariant

This read-only audit traced `IFC -> export parser -> XLSX -> import -> IfcProcessor -> Output IFC` and evaluated this invariant:

> Exporting and importing a workbook without user changes must not cause unintended semantic changes.

The existing no-op test protects a narrow IFC2x3 fixture, but the general invariant is not yet proven for typed values, units, duplicate rows, formulas, old workbooks, or both supported IFC schemas.

## Current workflow

1. `scripts/export_ifc_elements_to_xlsx.py:343-532` parses STEP independently from `IfcProcessor`.
2. The workbook contains `STEP ID`, `GlobalId`, storey, actual IFC class, and selected editable columns.
3. `scripts/import_ifc_elements_from_xlsx.py:113-135` selects the first worksheet XML containing `STEP ID`.
4. Rows are matched to the current source IFC only by `STEP ID` (`:368-380`).
5. Blank means no change; `<CLEAR>` is the explicit clear token.
6. Changes are applied to a fresh `IfcProcessor`, then written to Output IFC (`:453-454`).

## Identity contract

| Value | Current role | Assessment |
|---|---|---|
| `STEP ID` | Primary import key | Stable only inside the exact source IFC version |
| `GlobalId` | Exported read-only context | Not used to detect workbook/source conflicts |
| Actual IFC class | Exported read-only context | Not used to verify row identity |
| Source fingerprint | Not exported | Required to detect an old workbook |

Read-only columns are ignored by name (`READ_ONLY_HEADERS`, line 21), but are not protected in Excel. Styling is advisory only.

## Confirmed risks

| Severity | Issue | Evidence | Current result | Required correction |
|---|---|---|---|---|
| Critical | Typed Pset values become text after edit | `_set_single_value()`, lines 168-184 | `IFCBOOLEAN`, numeric, identifier and other wrappers are written as `IFCTEXT` | Preserve the existing IFC wrapper and validate by type |
| High | Old workbook can target a changed IFC | Import matches only by STEP ID, lines 368-380 | A reused ID may update the wrong element | Export fingerprint and validate STEP ID + GlobalId + IFC class |
| High | Duplicate rows are applied sequentially | Row loop, line 368 | Last duplicate effectively wins | Reject duplicate STEP IDs during preflight |
| High | Duplicate headers silently collapse | `header_map` dict, line 353 | Last duplicate column wins | Reject duplicate normalized headers |
| High | Output write is not fully atomic | Direct `proc.write(output_ifc)`, line 454 | Interrupted write may leave a partial output | Write temporary file, validate, then atomically replace |
| Medium | Formula handling is implicit | Cell XML reader, lines 50-92 | Cached formula result may be used; missing cache looks blank | Reject formulas in editable cells or define explicit semantics |
| Medium | First matching physical sheet wins | `read_xlsx_table()`, lines 113-135 | Added worksheet can change import source | Resolve workbook relationships and reject ambiguity |
| Medium | Quantity parsing is not strict enough | `_set_quantity_value()`, lines 191-225 | A numeric prefix can be accepted from malformed text | Require a full match and explicit locale/unit policy |

## Proposed interchange contract

- Workbook metadata: contract version, source fingerprint, IFC schema, export timestamp.
- Row identity: `STEP ID + GlobalId + actual IFC class`.
- Blank cell: no change.
- `<CLEAR>`: intentional clear for supported fields only.
- Deleted row or column: no deletion.
- Duplicate identity/header, formula, malformed typed value, or source conflict: fail preflight before mutation.
- Preserve the original IFC scalar type and unit when editing an existing value.
- Apply all edits in memory, write a temporary IFC, reopen/check it, then replace Output IFC.

## Required regression tests

1. Boolean, logical, integer, real, identifier, enumeration, measure, and quantity round-trips.
2. IFC2x3 and IFC4 no-op round-trips.
3. Duplicate rows and duplicate columns rejected.
4. Reordered rows and columns accepted.
5. Deleted rows/columns produce no deletion.
6. Formula cells rejected or handled by documented policy.
7. Old workbook/source fingerprint conflict detected.
8. Failed import leaves Source and existing Output unchanged.

## Remediation order

1. Type-preserving import.
2. Workbook provenance and conflict detection.
3. Complete preflight validation.
4. Atomic output write.
5. Replace the independent export parser with a projection over the canonical parser.

