# Excel Contract v1

## 1. Purpose

This document defines safe Excel export/import rules for REVIT-IFC Processor.

Excel roundtrip is powerful but risky. The contract protects IFC identity and prevents accidental destructive edits.

## 2. Core rule

```text
STEP ID is the primary row identity for Excel import.
```

Never match import rows by row index.

## 3. Workbook structure

The workbook may contain one or more sheets. Export currently creates `Elements` and `Summary`. Import must find the correct sheet by `STEP ID`, not by fixed sheet index.

A valid import sheet must contain:

- `STEP ID` column;
- at least one editable data column.

Recommended sheet name:

```text
Elements
```

But sheet name alone must not be the only detection rule.

## 4. Required columns

| Column | Required | Editable | Notes |
|---|---:|---:|---|
| `STEP ID` | Yes | No | Primary row identity. |
| `Actual IFC Class` | Recommended | No | Actual IFC class in the current export. |
| `GlobalId` | Recommended | No | IFC identity, if available. |
| `Storey` | Recommended | No | Spatial context. |
| `Name` | Recommended | Yes | Existing IFC attribute or mapped value. |
| `ObjectType` | Recommended | Yes | Product/general attribute. |
| `Tag` | Recommended | Yes | Identifier for model/drawings. |
| `Description` | Recommended | Yes | Product/general attribute. |

## 5. Column groups

Columns should be grouped logically:

```text
Identity
Product
General Attributes
Pset_Common
Manufacturer Information Properties
Qto_BaseQuantities
IfcMaterial
```

### 5.1 Identity group

Read-only:

- `STEP ID`
- `GlobalId`
- `Storey`
- `Actual IFC Class`
- `General Attributes.IFC Class`

### 5.2 Product group

Editable where mapped safely:

- `Product Name`
- `Description`
- `Object Type`
- `Tag`

### 5.3 Pset groups

Pset columns should preserve both:

- Pset name;
- property name.

Recommended header format:

```text
PsetName.PropertyName
```

Example:

```text
Pset_WallCommon.IsExternal
Pset_WallCommon.FireRating
Manufacturer Information.ProductName
```

The current exporter uses fixed groups from code rather than a generic `Other Psets` bucket.

## 6. Editable vs read-only columns

Read-only columns must be visually protected by style and ignored during import.

Read-only fields:

- `STEP ID`
- `Actual IFC Class`
- `GlobalId`
- `Storey`
- internal row numbers;
- derived report/status columns;
- calculated quantity fields unless explicitly enabled.

Editable fields:

- safe product/general text fields;
- existing Pset values;
- selected manufacturer fields;
- selected boolean/text/numeric fields with validation.

## 7. Empty value semantics

Safe v1 rule:

```text
Blank cell = no change
<CLEAR> = intentionally clear existing value
```

Reason:

- Blank cells are common in Excel editing.
- Treating blank as destructive clear can corrupt IFC data silently.

Import must report all `<CLEAR>` operations.

## 7.1 Current implementation gap

The importer is expected to follow the safe v1 rule:

- `Blank cell = no change`
- `<CLEAR> = intentionally clear existing value`

This behavior is covered by Excel contract tests.
Rebuilds and future changes must preserve these semantics and keep the regression tests passing.

## 8. Boolean semantics

Accepted input values:

| Excel value | IFC boolean meaning |
|---|---|
| `TRUE` | true |
| `FALSE` | false |
| `.T.` | true |
| `.F.` | false |
| `1` | true |
| `0` | false |
| blank | no change |
| `<CLEAR>` | clear value if field supports clearing |

Invalid boolean values must be skipped and reported.

## 9. Numeric semantics

Numeric import must preserve expected IFC value type where possible.

Rules:

- numeric-looking text may be converted only when target field is numeric;
- units in the same cell should be rejected unless that field explicitly supports unit parsing;
- comma/dot decimal handling must be consistent and documented;
- invalid numeric values are skipped and reported.

## 10. Missing Psets and properties

MVP/v1 rule:

```text
Import should stay conservative and predictable.
```

Current implementation note:

- by default, missing Psets/properties are not created;
- missing groups are skipped and reported;
- creation is allowed only when `create_missing_psets=True`;
- any created groups must be reported.

Future versions may expose additional creation policies behind explicit options.

## 11. Row matching rules

Import must:

- read `STEP ID` from each row;
- find matching IFC entity;
- skip rows with missing `STEP ID`;
- skip rows with unknown `STEP ID`;
- skip duplicate `STEP ID` rows unless a deterministic conflict rule exists;
- report all skipped rows.

## 12. Import report

Import report must include:

- source IFC path;
- input XLSX path;
- output IFC path;
- total rows read;
- rows updated;
- rows skipped;
- values updated;
- values skipped;
- invalid values;
- missing STEP IDs;
- unknown STEP IDs;
- read-only edits ignored;
- `<CLEAR>` operations;
- errors with tracebacks where relevant.

Import writes two report files next to `Output IFC`:

- `<output_stem>_import_report.json`
- `<output_stem>_import_report.md`

The import stats dictionary should return these report paths when available:

- `report_json`
- `report_md`

## 13. Export report

Export writes two report files next to `Output XLSX`:

- `<output_xlsx_stem>_export_report.json`
- `<output_xlsx_stem>_export_report.md`

The export report currently includes:

- `source_ifc`
- `output_xlsx`
- `rows_exported`
- `editable_columns`
- `editable_headers`
- `selected_groups`
- `exported_groups`
- `summary_entries`

## 14. Safety requirements

- Import should not overwrite the source IFC directly.
- Import should write to Output IFC.
- Import should produce a report or structured summary next to Output IFC, or at least in the UI/log.
- Import should ignore read-only column edits.
- Import should not silently create missing data structures in v1 unless the contract explicitly allows it.
- Import should never change `STEP ID`, `Actual IFC Class` or `GlobalId`.

## 15. Recommended visual styling

- Read-only identity columns: locked/neutral style.
- Editable columns: highlighted style.
- Warning/report columns: separate style.
- Header rows: frozen if possible.
- Filters: enabled if possible.

The exact colors are UI/design implementation details, but editable columns must be visually obvious.
