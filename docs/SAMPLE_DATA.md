# SAMPLE DATA

This document describes the sample files needed for reliable testing.

## Principles

The project should be tested with both small and large IFC files.

Small files are for fast smoke tests. Large files are for viewer performance, background loading, and cache behavior.

## Small IFC sample

Purpose:

- Fast application launch and workflow testing.
- Processing pipeline smoke test.
- Excel export/import check.
- Viewer selection sanity check.

Recommended characteristics:

- Contains Project / Site / Building / Storey hierarchy.
- Contains several element classes: walls, slabs, beams, columns, doors/windows if available.
- Contains at least several Psets.
- Contains some empty values.
- Contains known Level or IfcSpatialContainer.Level values.

Expected behavior:

- Loads quickly.
- Structure tree builds without noticeable delay.
- Processing finishes successfully.
- XLSX export contains stable STEP IDs.
- Viewer click and tree click remain synchronized.

## Large IFC sample

Purpose:

- Stress-test viewer and tree behavior.
- Validate background structure loading.
- Test zoom-to-selection fallback chain.
- Test metadata cache behavior.
- Test selection stability on real project files.

Known example mentioned in project context:

```text
Кіпр 1_КР_Р_190626.ifc
```

Expected behavior:

- UI remains responsive during structure loading.
- Selection does not disappear after viewer click.
- Psets appear in Properties when available.
- Repeated selection is faster after metadata is cached.
- Zoom-to-selection works or degrades gracefully through fallback.

## Excel sample

Purpose:

- Test export/import roundtrip.
- Verify blank cell behavior.
- Verify `<CLEAR>` token behavior.
- Verify read-only fields are protected.

Recommended edits:

- Change `ObjectType` for 2–3 known elements.
- Change `ProductName` for 2–3 known elements.
- Leave several editable cells blank.
- Use `<CLEAR>` in one editable cell.
- Add one row with non-existing STEP ID.
- Try changing IFC Class in one row.

Expected behavior:

- Valid changed values are updated.
- Blank cells are skipped.
- `<CLEAR>` clears explicitly.
- Non-existing STEP ID is reported as skipped/missing.
- Read-only field changes are ignored or reported, never applied silently.

## Broken/edge-case IFC samples

Useful edge cases:

- Element without spatial container.
- Element with missing Level.
- Element with duplicate or noisy Revit assemblies.
- Element with missing Name/ObjectType/Tag.
- IFC with many Psets.
- IFC with unusual vendor-specific properties.
- IFC with malformed STEP line.

Expected behavior:

- Application does not crash.
- Errors are reported clearly.
- Invalid items are skipped or listed in report.
- Source IFC is never modified in place.

## Naming convention for samples

Suggested local folder:

```text
test_data/
  small/
  large/
  excel/
  broken/
```

Do not commit confidential client models unless explicitly allowed.

For private project models, use sanitized copies or keep them outside the repository.
