# IFC Validation Engine Audit

## Existing architecture

Validation is implemented by `IfcProcessor.validate()` (`process_ifc.py:1236-1349`). It reads the processor indexes after cleanup and returns a `list[str]` containing text-prefixed `OK`, `WARN`, and `FAIL` messages. `ProcessingWorker` runs it off the UI thread and adds the strings to processing reports.

Validation currently:

- is independent of the UI;
- appears read-only and deterministic for a fixed processor state;
- reports coarse worker progress;
- has no cancellation;
- has no stable rule IDs or structured severities;
- cannot reliably attach an issue to STEP ID or GlobalId;
- cannot run a single named rule through a public rule API;
- validates product cleanup expectations, not complete IFC conformance.

## Confirmed problems

| Severity | Problem | Effect |
|---|---|---|
| High | Results are unstructured strings | UI/report consumers must parse text and cannot reliably filter or navigate |
| High | Element identity is absent from most results | A user cannot jump directly to the failing object |
| High | Scope can be mistaken for full IFC validation | An `OK` result does not prove schema or relationship integrity |
| Medium | No cancellation | A long future ruleset cannot be stopped safely |
| Medium | No schema compatibility metadata | IFC2x3- and IFC4-specific rules cannot be selected explicitly |
| Medium | No shared validation context | More rules would encourage repeated full-model traversals |

## Minimum target architecture

A plugin framework is not justified. Four small concepts are enough:

- `ValidationContext`: processor, schema, source fingerprint, shared indexes, cancellation check.
- `ValidationRule`: stable metadata plus `run(context)`.
- `ValidationIssue`: rule ID, severity, category, message key/arguments, STEP ID, GlobalId.
- `ValidationResult`: issues, duration, cancelled flag, source fingerprint.

A ruleset can initially be a configured ordered list of rule IDs.

## Rule lifecycle

1. Parse IFC and build shared indexes once.
2. Select rules compatible with the detected schema.
3. Run in deterministic order.
4. Report progress between rules or batches.
5. Check cancellation between batches.
6. Sort issues by rule ID and entity ID.
7. Invalidate cached results after any mutation.

Parallel execution is not recommended until the processor is explicitly immutable/thread-safe for validation.

## Test strategy

- Every rule gets positive, negative, IFC2x3 and IFC4 cases where relevant.
- Validation must not mutate processor lines, indexes or output.
- Repeated execution must return identical structured results.
- Cancellation must stop within a defined latency.
- Element issues must resolve to STEP ID and GlobalId.
- Shared indexes must produce the same result as isolated reference implementations.

## Migration plan

1. Wrap existing messages in structured issues without changing rule behavior.
2. Assign stable IDs and categories.
3. Extract one rule at a time from `validate()`.
4. Add schema metadata, progress and cancellation.
5. Add integrity rules separately from product cleanup rules.

