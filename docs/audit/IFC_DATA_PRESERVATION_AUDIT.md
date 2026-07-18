# IFC Data Preservation Audit

## Preservation model

`IfcProcessor` retains original STEP lines and writes unchanged entities back, so unknown entities and attributes are generally preserved. Data loss occurs primarily through explicit cleanup steps and typed Excel edits, not because the application rebuilds the whole IFC from a reduced UI model.

## Confirmed data loss

| Severity | IFC concept | Transformation | Evidence | Consequence |
|---|---|---|---|---|
| Critical | Type assignments | Deletes every `IFCRELDEFINESBYTYPE` | `process_ifc.py:1215-1234` | Elements lose type-object relationships |
| Critical | Material assignments | Deletes every `IFCRELASSOCIATESMATERIAL` | `process_ifc.py:1215-1234` | Materials, layer sets, or profile sets may become detached |
| High | Presentation layers | Deletes every `IFCPRESENTATIONLAYERASSIGNMENT` | `process_ifc.py:1215-1234` | Layer metadata is removed from output |
| Critical | Property value types | Edited values are written as `IFCTEXT` | `scripts/import_ifc_elements_from_xlsx.py:168-184` | Boolean/numeric/identifier semantics are lost |

The first three operations are intentional Trimble-oriented normalization, but they remain real IFC data deletion and must be opt-in, visible in reports, and protected by fixtures.

## Probable loss or semantic change

- Pset filtering intentionally removes unselected relations and properties.
- Empty-property cleanup removes the property entity, not just its empty value.
- Duplicate-assembly cleanup may merge entities that share members but differ in metadata unless fixtures prove the matching rule.
- Positional product-field editing may be unsafe across IFC entity signatures and schemas.

## Potential risks requiring tests

- IFC2x3/IFC4 positional differences.
- `IfcPropertyEnumeratedValue`, list, bounded and reference values.
- Property-specific and project units.
- Classifications, OwnerHistory, predefined types and nested materials.
- Multiline/edge-case STEP syntax in the independent Excel exporter.
- Custom and unsupported entities not displayed by the UI.

## Safe transformations

- Viewer selection and visibility do not persist into IFC.
- Geometry and snapshot representations are derived and are not used to write IFC.
- Blank Excel cells do not clear values.
- Identity columns are ignored by the importer.
- UI prevents Source IFC and Output IFC from being the same path.

## Required safeguards

1. Make destructive relation removal explicit and separately selectable.
2. Report exact deleted entity IDs, relation types and affected objects.
3. Preserve typed property wrappers during Excel edits.
4. Add a post-write integrity check for unresolved references and duplicate GlobalIds.
5. Compare preservation before/after by IFC concept, not only textual output.

## Required fixtures

- IFC2x3 and IFC4 minimal equivalents.
- Element with type and material relations.
- Custom Pset with all scalar and complex property forms.
- Quantities with explicit and project units.
- Classification and OwnerHistory relations.
- Unsupported/unknown entity fixture.
- Assemblies with identical members but different metadata.

## Remediation order

1. Protect type/material relationships.
2. Preserve Excel value types.
3. Add schema and unit fixtures.
4. Add integrity validation and deletion reports.
5. Tighten assembly and Pset cleanup policies.

