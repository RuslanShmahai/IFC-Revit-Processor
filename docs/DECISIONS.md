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

## 10. Bug: rebar/thin geometry z-fighting through solid elements at distance

### Symptom

Thin embedded geometry (reinforcement/rebar) visibly "bled through" solid elements (concrete beams/slabs) when the camera was zoomed out or at a moderate distance; correct up close.

### Cause

Classic z-fighting from depth-buffer precision loss. The initial camera clip configuration used `near = 0.01`, `far = 1000000` - a `far/near` ratio of 100,000,000:1, far beyond what a standard (linear, non-logarithmic) depth buffer can represent with useful precision at typical viewing distances.

Two follow-up attempts before finding the real fix:

- Tightening `near`/`far` to fixed smaller values broke large/offset models entirely (the viewer went blank) because Revit-exported IFCs can place geometry far from the world origin.
- Making `near`/`far` "adaptive" to the camera-to-target distance (`near = distance * 0.0005`, `far = distance * 50`, clamped) avoided the blank-viewer regression but did **not** actually improve the ratio - both terms scale linearly with distance, so `far/near` stayed a constant ~100,000:1 regardless of distance. The z-fighting persisted.

### Fix

Confirmed via the actual `@thatopen/components` source/docs (`SimpleRenderer` constructor signature): pass `{ logarithmicDepthBuffer: true }` as the third argument to `new OBC.SimpleRenderer(components, viewerViewport, { logarithmicDepthBuffer: true })`. This is the standard Three.js fix for scenes with a large depth range - it distributes depth precision logarithmically instead of linearly.

The adaptive near/far clip-plane logic (`configureCameraClipping`, recomputed on every `camera.controls` `"update"` event, not just at discrete fit/selection moments) is kept as a secondary safety net against the "viewer disappears" failure mode, not as the primary z-fighting fix.

### Do not

- Do not assume tightening or "adapting" near/far alone fixes z-fighting at this project's scene scale - check whether the ratio actually changes before trusting a near/far-only fix.
- Do not remove `logarithmicDepthBuffer: true` from the renderer constructor.

## 11. Bug: grid stayed visible despite `setGridVisible(false)`

### Symptom

The 3D grid was visible by default even though it is supposed to be hidden until the user checks "Show grid", and toggling the checkbox appeared unreliable.

### Cause

`setGridVisible()` used a wrong lookup and a wrong property, confirmed against the actual `@thatopen/components` source (`Grids`/`SimpleGrid` classes on GitHub):

- `Grids.list` is a `Map<string, SimpleGrid>` keyed by **`world.uuid`** (a string). The code looked it up with `gridsManager.list.get(world)` - the `world` object itself, not its `.uuid` - which is guaranteed to miss.
- Grid visibility is exposed only through the **`grid.config.visible`** setter (which itself toggles `grid.three.visible` and adds/removes the mesh from the scene). The code tried `grid.visible` and `grid.three.visible` directly - neither property exists on `SimpleGrid`.

Both bugs together meant the hide call always silently no-opped (through a `console.warn` fallback), regardless of timing or retries.

### Fix

```javascript
const grid = gridsManager?.list?.get?.(world.uuid) ?? null;
if (grid && grid.config) {
  grid.config.visible = visible;
}
```

### Do not

- Do not assume That Open component objects/managers expose a plain `.visible` property without checking - many use a `.config` object with setters that also handle scene membership.
- Before guessing at a third-party library's API from naming conventions, check the actual source (GitHub `ThatOpen/engine_components` / `ThatOpen/engine_fragment`) or `docs.thatopen.com` - this resolved two separate misdiagnosed "fixes" faster than further static-code guessing would have.

## 12. Known limitation: `Transparent` visibility action does not disable depth-write

### Symptom

Making a solid element (e.g. a concrete slab) transparent via the `Transparent` toggle does not reveal geometry positioned behind/inside it (e.g. embedded rebar) - the rebar stays fully invisible, not just faded.

### Cause

`FragmentsModel.setOpacity()` (`@thatopen/fragments@3.4.5`) only changes color/alpha; per its GitHub source (`HighlightManager.setOpacity` delegates into a Web Worker, whose internals are not part of the public API), there is no exposed way to disable `depthWrite` for the faded element. A faded-but-still-depth-writing element continues to fully occlude whatever is behind it in the depth buffer, even though it renders visually transparent.

### Rule

```text
Transparent = cosmetic fade only, still fully occludes by depth.
Hide = actually removes geometry from the depth buffer.
```

Use `Hide` (not `Transparent`) when the goal is to see what is behind or inside an element. Do not attempt to patch this via the library's private Web Worker internals - it is an architectural limitation of the batched/instanced rendering approach, not a bug in this codebase.

## 13. Known behavior: fine geometry disappears at distance, reappears when zoomed in

### Symptom

Dense/fine geometry (e.g. reinforcement mesh/mat) is missing when viewing a model from a distance, but appears correctly once the camera zooms in close.

### Cause

The That Open / Fragments runtime has a built-in Level-of-Detail (LOD) system (`material.isLodMaterial`, referenced in the polygon-offset material patch in `_render_html`) that swaps in simplified geometry at distance for performance on large BIM models. Very fine/dense geometry is not represented in the simplified LOD tier.

### Rule

```text
This is expected LOD behavior on large models, not a data-loss or rendering bug.
```

Do not attempt to disable/tune the LOD system to "fix" this without an explicit performance-tradeoff discussion - it exists specifically to keep large models responsive.
