# Technical Decisions and Bug Notes

## 1. Purpose

This file records important technical decisions, bug causes and rules that should not be forgotten during future development.

Product requirements belong in `PRD_IFC_Manager.md`; architecture belongs in `ARCHITECTURE.md`; this file explains why certain decisions exist.

## 2. Decision: position viewer as validation workspace

Decision:

```text
The embedded viewer is not the main product. It validates the cleanup result.
```

Reason:

- Generic IFC viewers are common.
- Product value is in Revit IFC cleanup, spatial correction, Pset filtering and Excel roundtrip.
- Viewer scope can easily explode into multi-IFC, BCF, comparison and coloring before the core workflow is stable.

Implication:

- Prioritize selection, structure tree, properties and visual validation.
- Keep advanced viewer features after MVP.

## 3. Decision: keep manual STEP parsing for current architecture

Decision:

```text
Current project uses manual IFC STEP parsing and writing without IfcOpenShell.
```

Reason:

- Existing pipeline is built around text-based processing.
- Portable distribution stays simpler.
- Current tool focuses on controlled post-processing of Revit IFC exports.

Risk:

- Regex/manual parsing can be fragile on complex IFC variations.
- Strong test coverage is required.
- Error reporting must be clear.

Do not:

- Introduce IfcOpenShell casually in one feature without architecture review.
- Mix two IFC processing approaches without a migration plan.

## 4. Decision: Excel import matches by STEP ID

Decision:

```text
Excel import must match rows by STEP ID, not row index.
```

Reason:

- Users sort/filter Excel sheets.
- Row order is unstable.
- STEP ID is the current stable row identity in this workflow.

Implication:

- Reordered Excel rows must still import correctly.
- Missing or duplicate STEP IDs must be reported.
- STEP ID must be read-only in export and ignored if edited.

## 5. Decision: blank Excel cell means no change

Decision:

```text
Blank cell = no change
<CLEAR> = intentional clear
```

This is part of the v1 Excel contract.

Reason:

- Blank Excel cells are common and easy to create accidentally.
- Treating blank as destructive clear can silently corrupt IFC data.
- `<CLEAR>` makes destructive intent explicit and reportable.

Implication:

- Import must skip blank cells.
- Import must report all `<CLEAR>` operations.

## 6. Bug: viewer selection reset after click

### Symptom

User clicks an element in 3D viewer. The element highlights, but the highlight disappears after approximately one second.

### Cause

Event chain:

1. Viewer click calls JS `reportElementClick(payload)`.
2. Python handles it through `_sync_selected_element_panel`.
3. `_sync_selected_element_panel` calls `_select_structure_entity(entity_id)`.
4. `_select_structure_entity` lazily expands the IFC structure tree.
5. Lazy tree expansion emits Qt `itemChanged` signals on intermediate nodes.
6. `_on_structure_item_changed` receives an event while tree state is not fully resolved.
7. At that moment `active_ids=[]` and `_current_structure_entity=None`.
8. The handler calls `_sync_viewer_selection(selection_ids=[])`.
9. JS receives empty selection and calls `controller.clear()`.
10. Viewer highlight is cleared.

### Fix

Use `_viewer_click_sync_in_progress` flag in `process_ifc_qt.py`.

Expected behavior:

- Set flag to `True` at the start of `_sync_selected_element_panel`.
- Clear flag later via `QTimer.singleShot(800, self._clear_viewer_click_sync_flag)`.
- In `_on_structure_item_changed`, if `active_ids` is empty and `_current_structure_entity is None` while flag is `True`, return early and do not clear viewer selection.

### Do not

- Do not remove `_viewer_click_sync_in_progress` without replacing it with an equivalent guard.
- Do not reduce the 800 ms delay without testing lazy tree expansion on large models.
- Do not allow intermediate tree signals to clear viewer selection.

## 7. Bug: Psets missing from Properties

### Symptom

After selecting an element, Properties displayed only basic fields such as Name, Tag, Description and ObjectType. Psets such as `Pset_WallCommon` or Dimensions were missing.

### Cause

`model.getItemsData([localId])` in `@thatopen/fragments@3.4.5` returns direct attributes of the IFC entity, not related Pset entities.

Psets are connected through IFC relationships such as `IFCRELDEFINESBYPROPERTIES`. Passing relation options to `getItemsData` did not solve the issue because the runtime ignored that pattern.

### Fix

Use `OBC.IfcRelationsIndexer`.

Expected flow:

1. Run `OBC.IfcRelationsIndexer.process(model)` after model load.
2. For selected localId, call `indexer.getEntityRelations(model, localId, "IsDefinedBy")`.
3. Resolve Pset entities.
4. For each Pset, call `indexer.getEntityRelations(model, psetId, "HasProperties")`.
5. Read property entities through `model.getItemsData(propIds)`.
6. Serialize `{ name, props: [{ label, value, unit }] }` payload to Python.

### Rule

```text
getItemsData does not return Psets directly. Use IfcRelationsIndexer.
```

## 8. Decision: separate active row from checkbox multi-selection

Decision:

```text
Tree active row and checkbox multi-selection basket are independent.
```

Reason:

- BIMVision-like behavior is easier to use for model review.
- User may inspect one element while keeping a multi-selection highlighted.
- Checkbox selection should not steal Details focus.

Expected behavior:

- Row click updates active element and Details.
- Checkbox toggle updates multi-selection highlight.
- Checkbox toggle does not change Details.
- Double-click may zoom without overwriting checkbox basket.

## 9. Decision: keep roadmap layers separate

Decision:

```text
Multi-IFC, BCF, model comparison and parameter coloring are not MVP features.
```

Reason:

- They are useful but can destabilize viewer foundation.
- MVP value comes from reliable IFC cleanup and validation.
- Adding too many workflow layers too early will slow release and increase bugs.

Implication:

- Add hide/isolate/show and stronger highlight first.
- Add coloring only after selection/visibility is stable.
- Add multi-IFC and BCF as separate roadmap stages.
