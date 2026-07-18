# IFC Risk-Based Test Strategy

## Current coverage

Strong areas:

- pipeline golden behavior;
- blank/no-change and `<CLEAR>` Excel semantics;
- read-only Excel columns and reordered rows;
- a narrow no-op Excel round-trip;
- structure/assembly indexes;
- native viewer IPC, selection and geometry chunking;
- report generation.

Critical gaps:

- typed Excel values and units;
- duplicate rows/headers, formulas and old-workbook conflicts;
- type/material/classification preservation;
- equivalent IFC2x3 and IFC4 edit fixtures;
- validation non-mutation, stable issue identity and cancellation;
- atomic output behavior;
- large-model time and peak-memory baselines.

## Recommended test pyramid

| Level | Purpose |
|---|---|
| Unit | STEP token, typed value, identity and header rules |
| Integration | Parser/exporter/importer/writer boundaries |
| Round-trip | Semantic preservation through IFC -> XLSX -> IFC |
| Regression | Every confirmed data-loss scenario |
| UI integration | File guards, reports and viewer synchronization |
| End-to-end | Real IFC2x3/IFC4 desktop workflows |
| Performance/memory | 100k, 500k and 1M element baselines |

## Fixture catalogue

| Fixture | Protected behavior |
|---|---|
| `minimal-ifc2x3.ifc` | IFC2x3 parsing and no-op output |
| `minimal-ifc4.ifc` | Equivalent IFC4 behavior |
| `wall-with-type.ifc` | Type assignment preservation |
| `wall-with-properties.ifc` | Typed scalar properties |
| `wall-with-quantities.ifc` | Quantities, decimals and units |
| `multiple-storeys.ifc` | Containment and reassignment |
| `duplicate-global-id.ifc` | Identity validation |
| `missing-global-id.ifc` | STEP-ID-only fallback |
| `custom-property-set.ifc` | Custom data preservation |
| `unsupported-data.ifc` | Unknown entity/attribute preservation |
| `unusual-units.ifc` | Unit conversion protection |
| `malformed.ifc` | Controlled failure and atomic output |
| `excel-round-trip.ifc` | Full Excel contract |
| `material-and-type.ifc` | Destructive cleanup safeguards |
| `classification.ifc` | Classification preservation |

Each fixture should be minimal and protect one named invariant.

## Core invariants

- GlobalId remains stable.
- No-op operations do not change IFC semantics.
- Validation does not mutate IFC.
- Viewer selection never changes IFC.
- Excel no-op round-trip preserves all supported information.
- Derived indexes match the current source generation.
- Unsupported information is preserved unless an explicit cleanup policy removes it.

## Prioritized backlog

1. Typed Excel round-trips.
2. Type/material relationship preservation.
3. Workbook/source conflict and duplicate validation.
4. Atomic output failure tests.
5. IFC2x3/IFC4 parity.
6. Units, custom and unsupported data.
7. Structured validation tests.
8. Large-model performance and memory tests.

