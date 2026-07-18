# Documentation Drift Audit

> Follow-up, 2026-07-12: the README IfcOpenShell wording, Excel boolean/numeric implementation status, destructive cleanup boundary, validation scope, and testing-gap labels were corrected after this audit. The historical findings below remain as evidence of what was verified; they should not be read as unresolved documentation work unless the implementation changes again.

## Documentation Accuracy Score

**Overall score: 84/100**

Reasoning:

- Most of the architecture, PRD, and decision documents now match the post-refactor codebase well.
- The biggest remaining drift is around Excel import typing, especially booleans.
- A smaller but still real drift remains in the top-level README wording around `IfcOpenShell`.
- The docs are generally better at describing intended behavior than at describing the exact type handling and destructive cleanup boundaries.

## Contradiction List

| Severity | Documentation says | Actual implementation | Evidence | Likely authoritative source | Risk | Recommended correction |
|---|---|---|---|---|---|---|
| Critical | Excel import accepts boolean semantics (`TRUE`, `FALSE`, `.T.`, `.F.`, `1`, `0`) and invalid booleans are skipped and reported (`docs/EXCEL_CONTRACT.md:150-165`, `docs/TESTING_CHECKLIST.md:82-83`) | The importer has no boolean-specific branch. It writes Pset values as `IFCTEXT(...)` in `_set_single_value()` and treats quantity updates separately in `_set_quantity_value()`; there is no boolean parser or typed boolean write-back | `scripts/import_ifc_elements_from_xlsx.py:168-225`, `scripts/import_ifc_elements_from_xlsx.py:233-274`, `scripts/import_ifc_elements_from_xlsx.py:368-447` | Code | Boolean IFC values can be round-tripped back as text, which is a data-fidelity bug, not just a doc mismatch | Update the importer and add tests, or narrow the docs to the values currently supported |
| High | `README.md` says the tool does IFC STEP processing "without IfcOpenShell" | The core cleanup pipeline still avoids `IfcOpenShell`, but the product now also ships a native viewer path that intentionally uses `ifcopenshell` for geometry/loading | `README.md:21-30`, `docs/DECISIONS.md:296-326`, `native_viewer_app.py:34-41`, `native_geometry_stream.py:1-9` | Mixed: code and decisions | New contributors can read the README as an absolute statement and miss the viewer exception | Rewrite the README bullet to say the core cleanup pipeline does not use IfcOpenShell, while the native viewer path does |
| Medium | `docs/EXCEL_CONTRACT.md` frames booleans and numerics as supported import semantics | Import currently treats most editable values as untyped text, with numeric special handling only for quantity-like fields | `docs/EXCEL_CONTRACT.md:154-176`, `scripts/import_ifc_elements_from_xlsx.py:168-225`, `scripts/import_ifc_elements_from_xlsx.py:259-274` | Code | The contract overpromises type validation behavior that is not implemented | Add a concrete type matrix to the contract and align the importer, or explicitly mark unsupported types |
| Medium | `docs/TESTING_CHECKLIST.md` asks for invalid boolean and numeric value reporting | The numeric path does reject malformed quantities, but boolean invalid-value reporting is not implemented because booleans are not parsed as a typed field class | `docs/TESTING_CHECKLIST.md:82-83`, `scripts/import_ifc_elements_from_xlsx.py:191-225` | Code | A checklist item may be giving reviewers a false sense of coverage | Split the checklist into implemented numeric validation and missing boolean validation |
| Low | `docs/ARCHITECTURE.md` / `docs/FILE_MAP.md` present the native viewer as process-isolated and split from the host | Correct, but the docs do not clearly state that the native subprocess is also a second cache owner (`.cache/native_viewer_geometry`) and that it retains its own independent tree and selection state | `docs/ARCHITECTURE.md:187-224`, `docs/FILE_MAP.md:10-15`, `native_viewer_app.py:912-925` | Code | Readers may understand the process split but miss the duplicated transient state and cache ownership | Add one sentence describing the native viewer as both a process boundary and a separate cache boundary |

## Missing Documentation

These are not contradictions, but they are under-documented relative to their risk:

1. Boolean IFC value round-trip behavior in Excel import/export.
2. Destructive cleanup semantics for `hide_trimble_extra_groups()`.
3. Snapshot cache lifecycle and expected growth behavior.
4. The exact identity mapping between `STEP ID`, `GlobalId`, `entity_id`, and `localId`.
5. The fact that the native viewer maintains its own tree and selection state, separate from the host.

## Obsolete Or Overly Broad Sections

| Section | Why it is stale or broad | Suggested update |
|---|---|---|
| `README.md` capability bullet about processing without IfcOpenShell | Too broad now that the native viewer intentionally uses `ifcopenshell` | Qualify it to the core cleanup pipeline only |
| `docs/EXCEL_CONTRACT.md` boolean semantics table | Reads as if fully implemented, but the importer does not honor typed booleans | Mark as target behavior or implement the type support |
| `docs/TESTING_CHECKLIST.md` boolean validation items | They describe a behavior that is not yet present | Either implement the behavior or split the checklist into implemented vs planned items |

## Proposed Update Order

1. Update `scripts/import_ifc_elements_from_xlsx.py` to implement or explicitly reject boolean property round-trips.
2. Update `docs/EXCEL_CONTRACT.md` to match the real importer behavior.
3. Update `docs/TESTING_CHECKLIST.md` so boolean validation is no longer implied if it is not implemented.
4. Update `README.md` to qualify the IfcOpenShell statement.
5. Add a short note to `docs/ARCHITECTURE.md` about the native viewer owning its own transient cache/state.

## Exact Documents Requiring Changes

- `README.md`
- `docs/EXCEL_CONTRACT.md`
- `docs/TESTING_CHECKLIST.md`
- `docs/ARCHITECTURE.md`
- optionally `docs/PRD_IFC_Manager.md` if you want the product summary to explicitly mention the native viewer's separate cache/state boundary
