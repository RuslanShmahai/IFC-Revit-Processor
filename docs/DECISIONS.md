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

## 14. Decision: native viewer becomes a full BIMVision-like replacement with live IFC editing (supersedes/updates #2 and #9's scope boundary for the viewer specifically)

Decision:

```text
The 3D viewer is being deliberately expanded from a validation-only workspace into a full
navigation/selection/visibility/editing surface, built on a native (IfcOpenShell-based) viewer
process, intended to fully replace the embedded That Open/Fragments viewer once it reaches parity.
Multi-IFC, BCF and IDS validation are confirmed future scope (previously "Later"/non-goals),
sequenced strictly after native-viewer navigation/selection/visibility + editing is proven on a
real large model.
```

Reason:

- The embedded That Open/Fragments (Three.js + `web-ifc` WASM) viewer has hard, unfixable-from-our-side limitations discovered across this project's own debugging history: a fixed WASM memory ceiling that hard-aborts on large real models (`Aborted(native code called abort())` on a 388 MB / ~3.6M-entity file), an undocumented/guessed third-party API surface (grid visibility, renderer construction options had to be reverse-engineered from library source rather than documented usage), and an architectural inability to disable depth-write for the `Transparent` action (a library limitation, not fixable in this codebase). See decisions #10-13.
- User (product owner) explicitly decided to pursue a full BIMVision-like replacement with live editing rather than continuing to patch around the JS library's limitations indefinitely.
- A native (IfcOpenShell) geometry pipeline sidesteps the WASM memory ceiling entirely and gives direct access to IFC mutation primitives already proven in `process_ifc.py`/`scripts/import_ifc_elements_from_xlsx.py`.

This does not relax decision #9's underlying reasoning (avoid destabilizing a stable core with too many workflow layers at once) - it changes WHICH features are being pursued and WHEN, not whether sequencing discipline matters. Multi-IFC/BCF/IDS remain explicitly deferred until the native viewer itself is proven.

Implication:

- Do not invest further in fixing/extending the legacy JS viewer beyond what's already stable; new viewer work goes into the native viewer.
- Reuse, don't reinvent, the legacy viewer's proven Python-side selection state machine (echo-window feedback-loop protection from decision #6, active-row/checkbox-basket separation from decision #8, Ctrl/Shift multi-select, assembly-aware selection expansion) - port it to drive the native viewer's IPC protocol via a shared module, rather than maintaining two divergent copies during the transition.
- IFC write-back for live editing reuses existing `IfcProcessor.modify()`/`add()`/`delete()`/`write()` primitives and the Excel-import mutation patterns (`_set_single_value`, `_set_product_field`, `rewrite_last_list`) - do not build a second, parallel IFC-mutation mechanism.
- Live editing must respect the same data-integrity rules already proven in `EXCEL_CONTRACT.md` (protected fields: `STEP ID`, `GlobalId`, `Actual IFC Class`; blank-means-no-change vs `<CLEAR>` semantics) - extract a shared policy rather than diverging into a second, inconsistent rule set.
- Editing model is session-of-edits-in-memory + explicit Save (not per-edit file rewrite) - `IfcProcessor.write()` reconstructs the entire STEP file and is expensive on 100s-of-MB files.
- Full-model geometry loading (not a capped/limited preview) is required from the first native-viewer milestone; this is the single highest technical risk in this direction and must be validated with a throughput/memory spike against a real large model (`ifcopenshell.geom.iterator`) before committing to a specific streaming architecture.
- `ifcopenshell` is now an approved, intentional dependency for the native-viewer code path specifically - this does not reopen decision #3 (manual STEP parsing stays the mechanism for the core cleanup pipeline in `process_ifc.py`; IfcOpenShell is scoped to viewer geometry/editing, not a wholesale replacement of the pipeline's parsing approach).
- Cross-process window embedding (making the native viewer's window a child of the main app window) is deferred - the native viewer's process isolation is a deliberate crash-safety property (protects the rest of the app from IfcOpenShell/OpenCASCADE crashes on malformed geometry) and is in tension with easy window embedding; do not casually give up process isolation to achieve a cosmetic single-window feel.

Do not:

- Do not treat this decision as blanket permission to add arbitrary "generic viewer" features - multi-IFC/BCF/IDS still require the native viewer to first prove parity + editing stability on a real model before design work starts on them.
- Do not silently let the legacy JS viewer and the native viewer's selection/visibility behavior drift apart during the transition period.

### Spike 0 result: full-model geometry extraction throughput (measured 2026-07-09, revised same day)

**First pass** used `ifcopenshell.geom.iterator`'s default `geometry_library="opencascade"` kernel against the real target validation file (`source/Кіпр_1_Р_АР_High.ifc`, 370.3 MB, 3,569,695 STEP entities, 27,927 `IfcProduct` entities), 16 threads:

```text
ifcopenshell.open(): 27.3s
Full geometry iteration (opencascade kernel): 600.5s (~10 minutes)
Elements with tessellated geometry: 24,292
Total vertices: 4,256,454 / Total triangles: 8,343,854
Average throughput: ~40 elements/second
```

This was flagged by the user as unacceptably slow (Trimble Connect opens the same source model in ~3 minutes) and prompted a follow-up A/B comparison across `geom.iterator`'s alternative `geometry_library` kernels (`cgal`, `cgal-simple`, `hybrid-cgal-simple-opencascade`) instead of accepting the first measurement as final.

**Finding: `geometry_library="opencascade"` (the default) is dramatically slower than the CGAL-based kernels for this model.** Settings-only tweaks (`weld-vertices=False`: 52.6 elem/s, coarser `mesher-linear-deflection`: 46.1 elem/s) barely moved the needle - the bottleneck is the kernel choice, not these settings. `cache-shapes=True` combined with `num_threads>1` **segfaults** (crashes the process) - this is a thread-safety bug in that setting under multithreaded iteration; do not combine `cache-shapes` with `num_threads > 1`.

**Revised full-model measurement with `geometry_library="hybrid-cgal-simple-opencascade"`, 16 threads:**

```text
Full geometry iteration: 25.4s (0.42 min)
Elements with tessellated geometry: 24,292 (0 errors)
Total vertices: 3,952,533 / Total triangles: 7,739,951
Average throughput: ~956 elements/second
```

This is a **~23.6x speedup** over the `opencascade` kernel, with comparable geometry density (93% of the vertex/triangle count - not a quality cut, just minor tessellation differences) and zero errors. Including `ifcopenshell.open()` (~27s), total extraction is well under a minute - faster than Trimble Connect's ~3 minutes for the same file. `geometry_library="cgal-simple"` was also fast (~560 elem/s in the short sample) but `hybrid-cgal-simple-opencascade` is the recommended default: it falls back to OpenCASCADE for edge cases CGAL's simplified kernel can't handle, which matters for a Revit export's inevitable messy/non-manifold geometry.

**Revised conclusion:** with the correct kernel, a full-model synchronous extraction is fast enough (~30-60s including file open) that a hard requirement for chunked/incremental streaming is less urgent than the first measurement suggested - but progressive delivery (start rendering as data arrives rather than waiting for the whole extraction) is still worth keeping as the design default, since it costs little to build in from the start and remains a safety margin against slower hardware, larger models, or the render/transfer side (not yet measured - binary transfer to the Three.js scene and GPU upload time for ~4M vertices/8M triangles is a separate, still-open question) turning out to be the next bottleneck.

**Do not:**
- Do not use `geometry_library="opencascade"` (the API default) for full-model native-viewer extraction - explicitly pass `geometry_library="hybrid-cgal-simple-opencascade"`.
- Do not set `cache-shapes=True` together with `num_threads > 1` - confirmed segfault.

Note: `tracemalloc`-based Python-heap memory tracking during the first spike is not meaningful (peak reported as 14 MB) because the actual geometry data lives in native C++ memory, not the Python heap - a future memory spike should measure OS-level process RSS instead if peak native memory becomes a concern at this scale.

## 15. Decision: keep Three.js/WebGL (in `QWebEngineView`) as the native viewer's render surface, do not switch to QOpenGLWidget/Qt3D

Decision:

```text
The native viewer's 3D rendering stays on a custom Three.js scene running inside QWebEngineView
(the same pattern already used in native_viewer_app.py's GeometryPreviewWidget), rather than
moving to a Qt-native render surface (QOpenGLWidget, Qt3D, or QtQuick3D).
```

Reason (researched, not assumed):

- The user's own performance bar - "comfortable with large models like BIMVision and Trimble Connect" - does not require abandoning WebGL. Trimble Connect's own 3D viewer (`WebglViewer`) is itself built on WebGL2, not a native desktop engine. BIMVision, by contrast, is a native OpenGL desktop app (its sibling engine BimCT explicitly documents "OpenGL 4.5 for Native Desktop") - the two reference products use different stacks, so matching both isn't about picking one technology.
- The actual root causes of this project's past viewer pain (z-fighting, undocumented grid/transparency API, WASM memory ceiling on large files) were bugs/limitations in the third-party `@thatopen/fragments` library, not inherent to WebGL as a technology. `native_viewer_app.py` already writes its own scene (`_make_html()`), not `@thatopen/fragments` - so the library-specific problems don't automatically recur, independent of this decision.
- `QWebEngineView` specifically (not WebGL in general) has documented, real performance overhead versus a standalone Chrome/Chromium process, from GPU buffer hand-off between Chromium's renderer and Qt's compositor (ANGLE/Qt RHI integration) and driver-specific quirks (e.g. some NVIDIA/Windows interop paths) - this is a genuine, evidenced cost of the chosen embedding, not a hypothetical one, and should be kept in mind if performance falls short later.
- The alternative (`QOpenGLWidget`) would mean hand-writing shaders, camera/orbit controls, and instancing/batching from scratch instead of reusing Three.js's mature implementations of all three - a materially larger engineering effort, for a performance ceiling that Trimble Connect's own WebGL-based product suggests is not actually necessary to hit "comfortable with large models."

Implication:

- Do not revisit this without new evidence (e.g. a real measured performance ceiling in the Three.js/`QWebEngineView` pipeline that specifically traces back to the `QWebEngineView` embedding, not to unoptimized scene code).
- The performance work that actually matters is the scene-side engineering already planned: binary geometry transfer (not JSON via `runJavaScript`), merged per-type draw calls, frustum culling, and porting the `logarithmicDepthBuffer`/adaptive-clipping fixes from decision #10 into this new scene from the start.
- If a future measurement shows `QWebEngineView`'s buffer hand-off overhead specifically (not general scene-code performance) is the bottleneck, `QOpenGLWidget` remains a valid fallback to revisit - but only with that evidence, not preemptively.

## 16. Known benchmarking artifact: `ifcopenshell.geom.iterator` throughput degrades under sustained back-to-back extraction runs

### Symptom

`native_geometry_stream.stream_geometry()` (Step 1 implementation, see decision #14) measured ~25s for a fresh/first extraction of the real validation model, matching the Spike 0 number - but repeated calls, including structurally-identical top-level (non-function) code, measured 75-130s on later runs within the same debugging session, with no clear correlation to code structure (function-wrapped vs top-level, with/without closures - all tested and ruled out via controlled A/B/A comparison within a single process).

### Cause (most likely, not fully proven)

Sustained CPU thermal/frequency throttling from running the full 16-thread, multithreaded C++ (OpenCASCADE/CGAL) extraction pipeline many times in rapid succession with no cooldown between runs, while iterating on this feature. A controlled same-process test (extraction run 1: 24.5s, run 2 immediately after: 87.6s, run 3 immediately after that, using the *exact same code as run 1*: 131.5s) showed monotonically increasing time regardless of code structure, which rules out a code-level regression and points to cumulative system/thermal load instead.

### Rule

```text
A single, fresh extraction run is representative of real user experience (~25s on the
validation model). Do not use back-to-back repeated benchmark runs without cooldown
gaps to judge stream_geometry()'s performance - they will show misleadingly worse
numbers that do not reflect actual usage (a user opens one model at a time, not ten
in immediate succession).
```

### Do not

- Do not "optimize" `native_geometry_stream.py`'s Python-side code further based on repeated-run benchmark numbers alone - per-phase instrumentation (see decision #14) already confirmed Python-side overhead is under 1 second total; the variance is external to this module's code.
- Do not treat a single slow repeated-run measurement as a regression without first re-testing after a cooldown period or in a fresh process after idle time.

## 17. Step 1 (streaming geometry pipeline) implementation complete, pending manual visual QA

New files: `native_geometry_stream.py` (streaming `ifcopenshell.geom.iterator`-based extraction, per-IFC-type grouping with numpy accumulation, binary chunk serialize/deserialize - see decision #14 for the format and kernel choice). Modified: `native_viewer_app.py` (`StreamingGeometryWorker` writes chunks to `.cache/native_viewer_geometry/<hash>/` served over HTTP via a per-process `WorkspaceFileServer` instance, reusing that class unmodified; `load_source()` routes full-model loads to the new worker while the existing single-entity-focus path is untouched), `_make_html()`'s JS scene (binary chunk fetch+parse, merged per-type `THREE.BufferGeometry` rebuilt incrementally as chunks arrive, `logarithmicDepthBuffer: true` + adaptive near/far clipping ported from decision #10, `entityRanges` bookkeeping scaffolded for Step 2's selection/raycasting).

End-to-end Python-side verification (automated, via a smoke test driving `GeometryPreviewWidget` exactly as the real UI would, against the actual 388 MB / 24,292-element validation model): 49 chunks emitted, 0 failures, chunk files on disk deserialize correctly, final chunk correctly flagged `isFinal`. Full `pytest` suite (34 tests) passes.

**Not verified: actual rendered output in the live WebEngine window** (correct geometry appearance, camera framing, z-fighting absence, frame rate during navigation) - this requires a human looking at the running app; no browser/computer-use tooling was available to automate it. This is the one remaining gate before considering Step 1 done, per the plan's stated acceptance criterion.

Known simplification, deferred rather than blocking: chunks are grouped/ordered by IFC type only, not additionally by storey/spatial proximity as the original plan suggested for progressive-loading UX - skipped because extraction is already fast enough (tens of seconds, not minutes) that the "see a coherent partial building early" concern motivating storey-ordering is less pressing than originally assumed. Revisit only if manual QA shows the loading sequence looks incoherent in practice.

### First manual QA round: found and fixed - mixed-content blocking silently dropped every geometry chunk

First real manual test (real model, real window): Python-side status correctly showed "24292 elements streamed (complete)" - the whole extraction/transfer pipeline ran without error - but the 3D view showed nothing (`No preview geometry available`, only the grid/axes helper visible).

**Cause:** `GeometryPreviewWidget.activate_3d()` loaded the page via `setHtml(html, QUrl("https://example.invalid/"))` - a placeholder HTTPS origin, pre-existing from before Step 1 (harmless for the old code path, which passed mesh data as JSON arguments directly through `page.runJavaScript()`, no `fetch()` involved). Step 1's new binary-chunk transfer added `fetch(url)` calls to `http://127.0.0.1:<port>/...` (the local `WorkspaceFileServer`). A page loaded under an `https://` origin fetching `http://` resources is blocked by Chromium's mixed-content policy - every `fetch()` call failed, but the failure was invisible: the Qt-side status label only reflects Python-side extraction progress (always showed "complete" correctly), not whether the JS-side `fetch()`/parse actually succeeded, and the JS-side status text update only happens inside `loadGeometryChunk()`'s own try/catch, which a rejected `fetch()` should still reach - but was never visually inspected before this report since no browser console access was available during automated verification.

**Fix:** `activate_3d()` now starts the geometry HTTP server first and loads the page under that server's own origin (`QUrl(self._geometry_server.base_url)`, i.e. `http://127.0.0.1:<port>/`) instead of the placeholder `https://example.invalid/` - makes the page and the chunk URLs same-origin/same-scheme, avoiding mixed-content blocking entirely. Also added a defensive `if (window.__loadGeometryChunk) { ... }` guard around the JS call site (matching the existing `window.__thatOpenBridge && ...`-style guard convention already used in the legacy viewer), in case a chunk arrives before the page's `<script type="module">` has finished registering its window-level functions.

**Rule:**

```text
Any new fetch()-based data transfer into a QWebEngineView page must use a page
base URL on the SAME origin/scheme as the server being fetched from - a
placeholder/fake base URL (as used historically for argument-injection-only
pages) will silently mixed-content-block real HTTP fetches with no visible
error on the Python side.
```

**Do not:** assume a Python-side "success" status reflects JS-side success when the JS does asynchronous work (fetch, parse) that Python cannot observe the outcome of - verify visually or add an explicit round-trip acknowledgment (e.g. an `event` sent back from JS on successful chunk apply) rather than trusting the dispatch-side status alone.

Verified after the fix: the geometry chunk HTTP server itself was independently confirmed working (a direct `urllib.request.urlopen()` against a test file through `WorkspaceFileServer` returned the correct bytes/content-type) - the bug was specifically the page origin, not the server.

### Second manual QA round: mixed-content fix alone was not enough - a second, unrelated pre-existing bug found

After the mixed-content fix, the user's re-test still showed no geometry. Added JS console-message capture (`ViewerWebPage`, already used by the legacy viewer's `viewer_web.py` - reused directly rather than writing a second console-capture class) to `GeometryPreviewWidget` to get real diagnostic data instead of continuing to guess.

**Finding: zero console messages were ever captured, across a fully successful 24,292-element extraction run.** Direct JS-state queries (via `page.runJavaScript(..., callback)`) confirmed `window.__loadGeometryChunk` was correctly registered (`typeof` returned `"function"`), yet the page's status text never changed from its initial value - meaning the function was registered but never actually being invoked.

**Cause: a pre-existing bug in `GeometryPreviewWidget._run_js()`, predating Step 1 entirely** (it also silently broke the old `window.__loadPreview`/`__clearPreview`/`__fitScene` calls used by the single-entity focus-preview path, though that was masked because the Qt-side status label for that path was always driven by Python-side worker completion, not by any JS-side confirmation):

```python
def _run_js(self, script: str) -> None:
    if not self._web_ready or not hasattr(self, "web_view"):
        return
    page = self.web_view.page()
    ...
```

The attribute is `self._web_view` (leading underscore) everywhere else in the class - `hasattr(self, "web_view")` (no underscore) checks a name that never exists, so it is always `False`, so `_run_js` always returned before ever calling `page.runJavaScript()`. No JS this method was ever asked to run - old or new - actually ran, with no error anywhere, because the method's own guard silently no-opped every call.

**Fix:** corrected to check `self._web_view is None` and call `self._web_view.page()`.

**Rule:**

```text
A silently-wrong hasattr()/attribute-name guard is one of the hardest classes of
bug to spot from behavior alone, because it looks identical to "the callee did
nothing" rather than "the caller never ran" - when a Qt->JS bridge call
produces zero effect AND zero errors, suspect the dispatch guard itself before
the JS logic.
```

After this fix, a full-model extraction+load run reached 24,000 of 24,292 elements loaded and rendering correctly (98.8%) - confirmed via direct JS-state polling, not just the Python-side status label this time. A third, smaller issue remained: `rebuildTypeMesh()` recomputed `geometry.computeVertexNormals()` over the WHOLE accumulated buffer on every single chunk arrival for a growing type, which is O(total size) per chunk and therefore O(n * chunkCount) overall - this was visibly stalling progress near the end of the load as accumulated buffers grew large. Fixed by only computing normals on the chunk stream's final chunk (deferring per-type lighting correctness until the model finishes loading - an accepted progressive-loading trade-off, with a correctness fix to also recompute normals at completion for any type whose last data arrived in an earlier, non-final chunk, not just types present in the literal final chunk).

**Still open as of this writing:** even after the normals fix, repeated test runs consistently reached exactly 24,000/24,292 elements (not the full 24,292) within the observed polling window, always short by the same final ~292-element chunk. This is a narrower, unconfirmed remaining issue - possibly the final HTTP fetch racing against the Python worker/server process's own lifecycle (an earlier test run logged a `ConnectionResetError` on the local HTTP server, though not confirmed to be the same request), or the final normals-recompute-for-all-remaining-types pass simply taking longer than the test's polling window to finish synchronously. Needs either a longer observation window or real browser devtools access to resolve definitively - flagged to the user for their live-GUI test rather than continuing speculative automated debugging indefinitely.

**Third manual QA round: geometry renders end-to-end, three new defects found and fixed.** User's live-GUI screenshot confirmed the Python side reached full completion ("24292 elements streamed (complete)") and real geometry rendered - the "stuck at 24000" issue above did not reproduce in the live GUI (the `(complete)` status was reached; the JS-side overlay label showing "24000 elements loaded..." at the moment of the screenshot is believed to be a stale/lagging label update, not missing geometry - the rendered model already showed a complete building shape). Three new, distinct defects were visible in the screenshot and fixed:

1. **Model rendered rotated ~90 degrees.** IFC world coordinates are Z-up; three.js scenes (camera, `OrbitControls`, `GridHelper`, `AxesHelper`) are Y-up by convention. Nothing in `_make_html()`'s JS converted between the two - the loaded geometry was Z-up data rendered directly into a Y-up scene. Fixed by rotating only the loaded-geometry `group` (not the scene/grid/axes helpers, which are already authored for Y-up) by `-Math.PI / 2` around X.
2. **Model rendered at the wrong scale.** `native_geometry_stream.py`'s `make_settings()` did not set `convert-back-units`, so `ifcopenshell.geom` returned geometry in the source IFC file's raw length unit (commonly millimeters for Revit-authored IFC) instead of meters - while the scene's grid/camera/lighting distances are all authored assuming meters. Fixed by adding `("convert-back-units", True)` to `make_settings()`.
3. **Glass (`IfcWindow`) rendered fully opaque, no transparency.** The geometry pipeline groups meshes by IFC type only, not by each element's actual IFC material/surface-style (extracting real per-element material/transparency was out of scope for Step 1 - the pipeline emits geometry only, no material/style data). `typeColor()` always produced a fully opaque `MeshStandardMaterial`. Fixed pragmatically, not by extracting real IFC material data: added `typeMaterialOptions(typeName)` returning `{ transparent: true, opacity: 0.35, side: THREE.DoubleSide }` specifically for `IFCWINDOW`, applied at both mesh-creation sites (`addMesh` and `rebuildTypeMesh`). This approximates glass by IFC type, not by actual material - a real fix (reading `IfcStyledItem`/surface transparency per element) is future work if type-based approximation proves insufficient once more model types are tested.

All three fixes verified via `py_compile` + `import` + full `pytest` suite (34/34 passing) - none are exercisable by automated tests (JS/WebEngine rendering), so they still require the user's live-GUI confirmation: correct upright orientation, correct real-world scale (compare against a known dimension in the model, e.g. building length), and visibly translucent glazing.

## 18. Native viewer Step 2: selection/visibility parity with the legacy viewer

Step 1 (streaming full-model geometry, see #14/#17) was confirmed working end-to-end by the user. Step 2 brings the native viewer's selection/visibility behavior up to parity with the legacy (That Open/Fragments) JS viewer, per the phased roadmap in #14. Full investigation (2 Explore agents + 1 Plan agent, cross-checked by direct reads) found the renderer-agnostic parts of the legacy state machine (`ifc_visibility.collect_structure_selection_ids`/`resolve_visibility_target_ids`, both pure Python) are directly reusable, but several pieces are genuine new design, not a 1:1 port. Recorded here so a future maintainer does not mistake these for accidental omissions.

**Regression found and fixed before anything else**: `native_viewer_app.py`'s `_select_entity` (used by every tree-click selection path) called `self.geometry_preview.load_source(self._source_path, focus_entity_id=entity_id)` - the OLD single-entity capped-preview reload path (pre-Step-1, `limit=1`). This reloads/replaces the entire scene, meaning selecting anything in the native tree was silently destroying the fully-streamed 24,292-element model Step 1 had just loaded. Fixed by removing that call entirely; selection is now highlight-only against the already-loaded scene (see below), and never calls `load_source()`/any worker again.

**Per-entity render-state model (JS-only, no buffer rebuild).** Reuses Step 1's `entityRanges` scaffolding (`{entityId, indexStart, indexCount}`, index-array offset/length pairs, monotonically increasing) directly as arguments to `THREE.BufferGeometry.addGroup(indexStart, indexCount, materialIndex)`. Each per-type merged mesh now holds a small fixed material-variant array (`[normal, selected, transparent, hidden]`, derived from the existing `typeColor()`/`typeMaterialOptions()`), and `geometry.groups` is recomputed from `entityRanges` + four in-memory `Set`s (`hiddenIds`, `isolateIds`, `selectedIds`, `transparentIds`) on every selection/visibility change - cheap (array iteration only, no vertex/index copy or GPU re-upload). Adjacent same-state ranges are coalesced into one group, so typical sparse selections stay far below one group per entity. Hidden entities use a `visible: false` material (three.js's `WebGLRenderer` skips a group's draw call when `groupMaterial.visible` is false) rather than removing index ranges - this keeps the "no buffer rebuild" property but means hidden geometry is still raycastable, so the click-resolution code explicitly skips hits that resolve to a currently-hidden entity and checks the next-closest hit instead. `Transparent` uses the same toggle semantics as the legacy viewer (`process_ifc_qt_app.py`'s `_transparentSelectionKeys`/`toggleSelectionTransparency`): if every id in the action's target set is already transparent, clear all of them; otherwise set all. **Not yet empirically verified**: group count at scale under heavy, non-contiguous selection/visibility changes on the full 24k-element model - flagged as an open risk for manual QA, not a blocker.

**`selection_changed` event payload key mismatch, fixed.** The native subprocess emitted `{"entity_id": ...}`, but the host's shared `_sync_selected_element_panel()` (`viewer_panel_selection_mixin.py`, used for both legacy and native origin) reads `payload.get("localId")` - the key the legacy JS click payload has always used. Native-origin selection was silently failing to populate the host's Details panel. Fixed by having the native subprocess additionally emit `"localId"` (and an explicit `"cleared"` key) in every `selection_changed`/clear event, and by having `process_ifc_qt_app.py::_on_native_viewer_message` copy `payload.get("localId")` through into `_selected_element_payload` (the one line of host-side change this step needed - the mixins' own dispatch logic, already correct and already tested by `tests/test_native_viewer_bridge.py`, was not touched).

**Echo-window: deliberately NOT ported.** The legacy 1.2s time-boxed echo-window (`_is_recent_viewer_selection_echo`/`_should_ignore_bridge_selection`) exists because the legacy transport is a fire-and-forget JS bridge with no request/response correlation, and two independently-signaling widgets (the Qt tree and the embedded That Open scene) are in play. The native viewer has exactly one signal-emitting widget on its own side (`self.structure_tree`) - so the same class of feedback loop (a programmatic selection change triggering `itemSelectionChanged`, which would re-emit `selection_changed` back to the host, which could re-apply and loop) is prevented at the source instead: `_apply_selection()` and the checkbox cascade (`_on_tree_item_changed`/`_set_checkbox_subtree_state`/`_update_checkbox_parent_state`) wrap all programmatic tree mutations in `structure_tree.blockSignals(True/False)`, the same pattern already used elsewhere in this codebase (`_clear_structure_check_selection`, `_select_structure_entity` in the legacy mixin) for the same purpose. No time-boxed heuristic is needed or present in the native viewer - this is an intentional simplification given the different architecture, not a gap.

**Ctrl+click/Shift+click: Qt's built-in `ExtendedSelection`, not the legacy's anchor-based port.** Confirmed with the user rather than assumed. The legacy tree needs custom anchor-based multi-select bookkeeping (`_handle_structure_item_multi_click`, `_selection_anchor_item`) because its tree is lazily populated (nodes expand on demand, with transient "Loading members" placeholder rows). The native tree is fully built upfront - `self.structure_tree.selectedItems()` after a Ctrl/Shift click already gives the correct multi-selection natively, with no anchor/placeholder edge cases to handle. `_on_tree_selection_changed` reads `selectedItems()`, expands each raw id through `collect_structure_selection_ids` (assembly-aware, reused unchanged), and unions the result for the 3D highlight - Details panel shows the first-clicked entity, matching the legacy "one active row even under multi-select" convention.

**Checkbox basket: reimplemented small, not ported wholesale.** `_set_checkbox_subtree_state`/`_update_checkbox_parent_state` in `native_viewer_app.py` are a close adaptation of `viewer_panel_tree_mixin.py`'s `_set_structure_subtree_state`/`_update_structure_parent_check_state` (confirmed trivially portable - the tri-state cascade only depends on `checkState()`/`childCount()`, not on the legacy tree's `UserRole` group-item dict shape, which the native tree doesn't have). By construction, checking a box never touches `_selected_entity_id`/`_show_entity`/`geometry_preview.set_selection` (disjoint signal handlers), so the active-row/checkbox-basket independence (#8) falls out automatically rather than needing an explicit port. Confirmed with the user: visibility (Hide/Isolate/Show All/Transparent) stays exclusively host-driven via IPC for this step - no native-local visibility buttons were added, so the checkbox basket (`self._checked_entity_ids`) is currently only exposed as internal state, not wired to any native-local action; it becomes a future consumer once/if native-local visibility UI is added. Confirmed with the user: no Element/Assembly selection-mode toggle was added to the native window either - `collect_structure_selection_ids`'s `IFCELEMENTASSEMBLY`-node branch already expands regardless of `selection_mode`, which covers the primary "click an assembly, select the whole assembly" case at the default `"element"` mode.

**Click-to-select.** `viewer_web.ViewerBridge`/`QWebChannel` (already used by the legacy viewer) reused unchanged - `native_viewer_app.py` previously had no JS-to-Python channel at all. `_make_html()` gained a `THREE.Raycaster` + click listener on `renderer.domElement`; a hit's `faceIndex * 3` is binary-searched against the hit mesh's (sorted) `entityRanges` to resolve an `entityId`, skipping hidden entities and trying the next-closest hit. Click-to-deselect (empty-space click clears selection) was included since it was nearly free once the raycaster existed.

Automated coverage: `tests/test_native_viewer_selection.py` (new) covers `_apply_selection` (multi-id, empty-clears), the checkbox cascade (down/up propagation, active-row independence), `set_selection`/`set_visibility` IPC plumbing (full id list applied, not just the first), and `_on_geometry_element_clicked`'s assembly-expansion/clear plumbing - all pure-Python-reachable via a `NativeViewerWindow.__new__()` stub (no full app construction needed). `tests/test_native_viewer_bridge.py` (host-side dispatch, pre-existing) required zero changes. Raycaster hit-resolution, multi-material rendering correctness, and the QWebChannel JS<->Python round-trip are **not** exercisable by pytest (no WebEngine/browser harness, same documented limitation as Step 1) - manual QA on the real model is required and not yet performed as of this writing.

**First manual QA round: instability/glitches during active interaction, root cause found and fixed.** User reported the native viewer "works unstably, glitches and crashes during active interaction" after Step 2 landed - full model load itself completed successfully first. Could not be reproduced against a small synthetic fixture in the sandboxed dev environment, and a requested standalone terminal run (`python native_viewer_app.py --path ...`) to capture a crash trace was not obtained from the user, so this was root-caused by static re-review of the interaction-only code paths added in this step (the only code newly exercised specifically "during interaction").

**Root cause: the click-to-select listener was bound to the browser's `'click'` event**, which also fires at the end of *every* `OrbitControls` drag gesture (orbit/pan) as long as pointerdown and pointerup land on the same element - not just on a genuine stationary click. This meant every camera-drag interaction was also triggering a raycast, a spurious select/deselect, a material/`geometry.groups` rebuild (`applyRenderState()`), and an IPC round-trip to the host (`selection_changed` event) - on every single drag release, i.e. continuously during normal camera navigation. This is consistent with "unstable/glitchy during active interaction": visual flicker from unwanted selection-highlight toggling and a steady stream of IPC events triggered by ordinary camera movement, not by anything the user was actually trying to select.

**Fix:** replaced the single `'click'` listener with the standard `pointerdown`/`pointerup` + movement-threshold pattern (`Math.hypot(dx, dy) > 5` treated as a drag, not a click) - the same disambiguation any three.js app combining `OrbitControls` with raycasting needs. Also wrapped the click-resolution logic in `try/catch` (defense in depth - a raycast/lookup exception should not silently break the listener for subsequent clicks).

**Still open / not yet confirmed:** whether this fully explains the reported crash (window disappearing entirely, not just visual glitching) as opposed to only the "unstable/glitchy" part, since a pure JS event storm would not normally take down the whole Qt process without a corresponding native (Python/Qt/GPU) failure. No crash trace was obtained to confirm a native failure mode. This fix is expected to substantially reduce the frequency of the interaction-triggered code path regardless, and should be re-tested by the user on the real model - if crashes persist specifically on deliberate clicks (not just camera dragging), that would point to a genuine bug in the raycast/render-state code itself rather than the event-storm theory, and would need the terminal trace to pin down further.

**Second manual QA round: click-vs-drag fix helped but the process still hangs (`ApplicationHang`, not a crash) during sustained camera rotation.** User confirmed interaction felt more stable after the click-vs-drag fix, but `python.exe` still froze and was force-closed by Windows after a period of active rotation - Event Viewer showed a generic "stopped interacting with Windows" (`ApplicationHang`) report, not an `ApplicationError`/faulting-module crash report. This is an important distinction: a hang means the Qt GUI thread stopped processing its event loop for long enough that Windows' watchdog killed it, not a memory-access violation. Comparing against the legacy (That Open) viewer under the same sustained-rotation load was not possible - that model does not even open in the legacy viewer (the original reason for building the native viewer at all, see #14).

Could not be reproduced in the sandboxed dev environment (no real GPU - offscreen/software rendering only) even with a 300-wall/3,614-element synthetic stress model driven by simulated sustained `QTest` mouse-drag input over 8 seconds - no hang, no console errors. This does not rule out a real GPU/driver-level stall under actual hardware-accelerated rendering at real-model scale (24k+ elements), which the sandbox cannot exercise.

**A second, independently real bug was found during this investigation** (not confirmed to be the hang's cause, but a genuine defect regardless): `clearPreview()`'s cleanup loop called `child.material.dispose()` unconditionally, but a type mesh's `material` can be either a single `THREE.Material` (nothing selected/hidden for that type) or an **array** `[normal, selected, transparent, hidden]` (Step 2's multi-material draw-groups, once any selection/visibility action had been applied to that type) - `Array.prototype` has no `.dispose()`, so this threw a `TypeError` and aborted the whole cleanup loop partway through on any reload that happened after a selection had been made, leaving stale meshes/buffers behind (verified via a headless repro: selecting entities, then reloading, then inspecting console output - fixed version reloads cleanly with no exception; the array-vs-single-material mismatch was unconditionally reachable, not a rare edge case). Fixed by normalizing to an array (`Array.isArray(child.material) ? child.material : [child.material]`) before disposing each entry.

**Mitigation applied regardless of whether it's the hang's root cause:** per-type meshes previously became permanently multi-material (`[normal, selected, transparent, hidden]` + `geometry.groups`, even with a single default full-range group covering "everything normal") the instant any geometry streamed in, for the lifetime of the session. Reworked `applyEntityGroups()`/`rebuildTypeMesh()` so a type mesh only uses the heavier multi-material/grouped form once a selection/visibility action has actually put at least one of its entities into a non-normal state (`hasSpecialState` check); otherwise it uses a single plain material with no groups at all, identical to Step 1's original approach. This removes sustained multi-material/draw-group overhead during ordinary camera navigation when nothing is selected/hidden - a plausible (not confirmed) contributor to GPU/driver-level instability under prolonged interaction, and a reasonable defensive simplification independent of that theory.

**Still open:** the hang has not been confirmed fixed - neither the click-vs-drag fix nor the material fast-path/dispose fix were validated against a real crash trace, since none was obtainable (Windows reported only a generic hang, not a faulting module). Recommended next diagnostic if the hang persists after these fixes: run with `set QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu` before launching to test whether the hang is GPU/driver-related (would rule in/out hardware acceleration as the cause) - not yet requested from the user as of this writing.

**Third manual QA round: user reports the viewer "worked fine until I started selecting elements in the structure [tree]".** This points away from the 3D-view/camera-rotation code paths (Steps addressed in the second round) and toward the structure-tree selection/checkbox code added in this Step (Task 11) - a genuinely different, more specific trigger than the earlier vague "during interaction" report.

**A real, plausible cause found by static review, not yet empirically timed (see caveat below): the checkbox cascade and the checked-id collection both do O(subtree size) / O(whole tree size) synchronous Qt widget-tree traversal.** `_set_checkbox_subtree_state` recursively touches every descendant `QTreeWidgetItem` of whatever was checked - checking a spatial container (Project/Site/Building/Storey) or a large `IfcElementAssembly` cascades through potentially thousands to tens of thousands of items on a real model (snapshot metadata showed 24,550 structure nodes for the user's real file). `_collect_checked_entity_ids` additionally re-scans the *entire* tree via `QTreeWidgetItemIterator` after *every single* checkbox toggle, regardless of subtree size. Each visited item requires at least one Python/C++ (PySide6) boundary-crossing call (`checkState()`, sometimes `setCheckState()`); at real-model scale this could plausibly add up to multiple seconds of uninterrupted synchronous work on the Qt main thread - long enough to trip Windows' `ApplicationHang` watchdog (the same failure mode Event Viewer already reported in the second QA round), independent of anything GPU/rendering-related.

**Fix:** converted `_set_checkbox_subtree_state` from recursive to iterative (explicit stack, same exact tri-state semantics preserved - PartiallyChecked still stops descent, since `state` is a fixed value never re-evaluated mid-traversal), and both it and `_collect_checked_entity_ids` now call `QApplication.processEvents()` every 500 items visited. This yields control back to the Qt event loop periodically during a large traversal instead of blocking it end-to-end, which prevents the hang-detection watchdog from firing regardless of how large the subtree/tree is - a well-established mitigation pattern for long synchronous Qt operations, not a full performance fix (the total wall-clock time for a very large checkbox toggle is unchanged, only its *uninterrupted* blocking duration is bounded).

**Caveat, stated plainly:** an attempt to empirically time this cascade against a large synthetic model (8,000 and 500-element variants, built via `ifcopenshell.api`) failed to reproduce meaningfully - the synthetic files built this way were not recognized correctly by this project's own manual STEP-based snapshot builder (`ifc_backend.build_snapshot`, the pipeline's own parser, deliberately independent of `ifcopenshell` per `docs/DECISIONS.md` #3/#14 - `ifcopenshell` is scoped to native-viewer geometry only, not tree/snapshot building), so the resulting structure tree was empty/malformed in the test harness. This is a test-methodology gap, not evidence against the theory - the fix was applied based on static code review (real, unconditional O(n) Qt-call cost, confirmed by reading the code, not measured) and is a defensible mitigation regardless of confirmed timing. Needs the user's live-GUI retest to confirm - and, unlike the earlier "vague interaction" reports, this one has a specific, easily-testable reproduction: check a checkbox on a high-level tree node (Project/Site/Building/Storey) or a large assembly and observe whether the freeze recurs.

**Fourth manual QA round: still crashes after checking a checkbox on an ordinary (non-container) element, not just on large spatial/assembly nodes.** This ruled out "only huge subtrees are at risk" and pointed at a gap the third round's fix missed: `_update_checkbox_parent_state` (walks *up* from the toggled item, recomputing each ancestor's tri-state from *all* of that ancestor's direct children) built its `child_states` via a full list comprehension over every sibling before checking anything, with no `processEvents()` yielding at all - unlike `_set_checkbox_subtree_state`/`_collect_checked_entity_ids`, which the third round already fixed. A "Walls" (or any type) loose-elements group under a storey can have thousands of direct children; toggling the checkbox on *any single one* of them - not just a container node - walks up to that group and scans every sibling, unconditionally, with no yield point. This is a more precise match for "crashes on checking a checkbox on an [ordinary] element."

**Fix:** rewrote `_update_checkbox_parent_state` to short-circuit as soon as the tri-state result is determined (stops scanning siblings the moment it has seen both a Checked and an Unchecked state, or any PartiallyChecked state - all of which force the result to PartiallyChecked regardless of the remaining siblings) and added the same periodic `QApplication.processEvents()` yield for the case where a determination still requires scanning many children (e.g. toggling the very last of many thousand same-state siblings). Also wrapped the whole `_on_tree_item_changed` cascade in `structure_tree.setEnabled(False)`/`setEnabled(True)`: since `blockSignals()` *discards* signals for changes made while blocked rather than deferring them, a queued user click processed reentrantly during one of the `processEvents()` yields could otherwise be silently lost (its own `itemChanged`/`itemSelectionChanged` would never fire) - disabling the tree for the cascade's duration prevents new interaction from being queued into that window at all.

All three cascade functions (`_set_checkbox_subtree_state`, `_update_checkbox_parent_state`, `_collect_checked_entity_ids`) now share the same yield-every-500-items pattern. `tests/test_native_viewer_selection.py`'s existing checkbox-cascade test (down/up propagation, PartiallyChecked on partial uncheck) continues to pass unchanged, confirming the short-circuit rewrite preserves exact tri-state semantics.

**Fifth manual QA round: the checkbox-cascade fix held.** User ran the standalone terminal repro again and this time exercised dozens of tree-row selections (many distinct entities, real IFC classes like `IfcWall`/`IfcRoof`/`IfcCovering`/`IfcPlate`) plus at least one checkbox click, with zero exceptions and zero unexpected process termination in the terminal output - a meaningfully more thorough interaction session than any prior round survived. Considered the crash/hang investigation for this Step closed pending final visual confirmation, since no further trace has been reproducible after the `_update_checkbox_parent_state` fix.

**Separately, a pre-existing (not Step 2) issue was surfaced during this same session: the 3D view flickers/stutters at rest.** Confirmed with the user this happens immediately after model load, before any tree click/selection is made - i.e. it is unrelated to this Step's selection/visibility/checkbox code (which only runs in response to user interaction) and was already present from Step 1. Not yet investigated - likely the same general class of issue documented for the legacy viewer (z-fighting / depth-buffer precision at distance for coincident or near-coincident geometry, see #10-#12), which the native viewer's `logarithmicDepthBuffer: true` + adaptive `configureCameraClipping()` (both already present since Step 1) may not fully cover for this specific model's geometry. Filed here as a known open item, out of scope for Step 2 - to be picked up as its own investigation.

## Native viewer idle-state flicker investigation (own item, distinct from Step 2)

**Follow-up clarification changed the picture:** the flicker was further characterized as "the whole model disappears for a fraction of a second and reappears" (not per-pixel surface flicker), affecting the whole visible volume at once (not just specific parts like glass/thin panels) - this rules out classic z-fighting (which is a per-pixel, spatially-localized artifact, not a whole-scene blank). Further, it does not require any interaction and, once it starts (after several minutes of use), it persists rather than being a one-off - consistent with either (a) a rare camera-state edge case that happens to recur, or (b) a genuine accumulating resource leak (JS heap or GPU memory) that eventually causes periodic frame drops/stalls.

**No code in this application periodically clears or reloads the 3D scene** (confirmed via `grep` - `clearPreview()`/`clearGeometryChunks()` are only ever called from `_reset_scene()`/`_start_full_worker()`, both exclusively at the *start* of a new `load_source()` call, never on a timer or any idle-state trigger). So a spontaneous "disappear and reappear" cannot be explained by application-level state management; it points at the rendering/browser/driver layer.

**Two candidate mechanisms identified and instrumented (not yet confirmed) rather than guessed at blindly:**

1. **OrbitControls NaN-state edge case.** `enableDamping` combined with certain floating-point conditions (a documented three.js/`OrbitControls` edge case near polar angles or very small vectors during spherical-coordinate conversion) can occasionally produce a NaN camera position/target. An invalid position/target yields an invalid view/projection matrix, which WebGL renders as nothing for that frame - visually indistinguishable from a momentary total blank. `configureCameraClipping()` previously only checked whether the *distance* between camera and target was finite, not the position/target vectors themselves. Fixed defensively: added `isFiniteVector3()` checks on both `camera.position` and `controls.target`, tracking the last known-good state and recovering to it (plus `console.error` logging) if either is ever found non-finite. **Caveat:** this only runs when `controls`' `'change'` event fires, which (per three.js's own internal EPS-based early-exit) should stop firing once damping has fully settled - so this fix may not even be reachable during a truly-idle (zero interaction for minutes) period; it primarily covers the case where the user's own recent interaction is still decaying via damping when the flicker occurs.

2. **Genuine WebGL context loss/restore.** Added explicit `webglcontextlost`/`webglcontextrestored` listeners on `renderer.domElement`, each logging via `console.error` (with a timestamp and a running loss counter) - since `ViewerWebPage.javaScriptConsoleMessage()` forwards every console message to the Python-side terminal/stderr, this gives an unambiguous, zero-guesswork signal if a real context loss is occurring (e.g. from a GPU driver TDR/reset event, a known Windows failure mode distinct from the `ApplicationHang` already seen and unrelated to it). Prior to this fix there was no listener at all, meaning if context loss genuinely occurred, the scene should have stayed permanently blank afterward (Chromium does not auto-restore GPU resources without app-side cooperation) - since the user reports the model *does* reappear, a full unrecovered context loss was already somewhat unlikely, but the instrumentation removes the ambiguity either way.

3. **JS heap growth over time.** Added a `performance.memory`-based (Chromium-only API, available in QtWebEngine) periodic sample every 30s, logging used/total JS heap size plus the current type-mesh count, via `console.log` (also forwarded to the terminal). A steadily growing `usedJSHeapSize` across many consecutive samples over several minutes would directly confirm a JS-side memory leak as the "starts after several minutes, then persists" mechanism; a flat/stable value would rule that theory out and point back toward a GPU/driver-level cause instead.

**Status: instrumented, not yet fixed.** None of the three additions above are confirmed to be *the* cause - they are diagnostic-grade fixes/probes specifically chosen because each produces an unambiguous, differently-shaped signal in the terminal output, to convert this from "flicker with three plausible-but-unconfirmed theories" into "flicker with direct evidence pointing at one specific mechanism" on the next test run. Needs a multi-minute live-GUI session (per the user's own repro: several minutes of use, flicker observed, left running) with the terminal output captured afterward.

**Result: all three theories ruled out by hard evidence.** User ran the instrumented build for ~6 minutes (12 heap samples at 30s intervals) and the flicker occurred during that window. Terminal output showed: JS heap flat at 9.5/9.5 MB across all 12 samples (no growth - rules out a JS-side memory leak), `context loss count: 0` throughout (rules out WebGL context loss/GPU driver TDR), and no "Camera state became non-finite" log ever appeared (rules out the OrbitControls NaN edge case, at least within this window). Follow-up confirmed the flicker is scoped to **only the 3D viewport** - the rest of the application window (structure tree, header, everything else) stays stable during the flicker. This rules out a general Qt/Windows-compositor-level (DWM) window-repaint issue, which would affect the whole window, not one embedded widget selectively.

**Current leading theory (not yet tested): `QWebEngineView`'s own accelerated-compositing pipeline occasionally failing to composite a finished Chromium frame into the Qt widget in time**, a documented, non-application-specific QtWebEngine/Chromium behavior on Windows (distinct from an actual GPU context loss, which was explicitly ruled out above - this would be a compositor/present-timing hiccup, not a resource loss) - would show as exactly this symptom (only the embedded WebEngineView's content blanks momentarily; the surrounding native Qt widgets, drawn through a separate path, are unaffected) and would not be fixable via three.js/JS scene changes, since nothing in the scene graph or its data is actually being lost or corrupted (consistent with the geometry always successfully reappearing). **Next diagnostic step, not yet requested from the user:** test with hardware GPU compositing disabled for QtWebEngine (`set QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu` before launching, same flag suggested earlier for the unrelated hang investigation but never actually tried) - if the flicker stops or becomes unreproducible with this flag, it confirms the compositing-pipeline theory and narrows the fix to a Chromium/Qt configuration change rather than any application code; if it persists identically, this theory is ruled out too and the investigation needs to continue elsewhere (possibly Windows Graphics Capture/DWM-level tooling, out of reach of this codebase's own instrumentation).

**Further elimination rounds, all negative:**
- `--disable-gpu` test was inconclusive/impractical: forces full software rendering, which made the initial streaming load itself stall (observed stuck at 13,500/24,292 elements) - too disruptive to reach a usable comparison state on this model size.
- `--disable-features=CalculateNativeWinOcclusion` (Windows' native-window-occlusion detection misfiring and pausing Chromium's rendering, a well-documented cause of exactly this symptom class in Electron/CEF/QtWebEngine apps on Windows) - tested, flicker identical, ruled out.
- Hybrid-GPU switching hitch (confirmed with the user: this is a laptop with integrated + discrete GPU) - tested by pinning `python.exe` to "High performance" (discrete GPU only) via Windows Graphics Settings, removing Windows' runtime GPU-switching decision entirely - flicker identical, ruled out.

At this point every applicable JS/WebGL-level cause (memory leak, context loss, NaN camera state) and every applicable Windows/Chromium-configuration-level cause (window occlusion detection, GPU switching, GPU compositing itself, so far as the inconclusive `--disable-gpu` result allows) has been tested and ruled out or left inconclusive.

**Applied regardless of root cause, as a legitimate independent improvement: switched from continuous to on-demand rendering.** `animate()` previously called `render()` unconditionally on every `requestAnimationFrame` tick forever, even with a fully static scene (idle camera, nothing selected) - constant GPU present/composite work for zero visual benefit. This is standard practice to avoid for CAD-like three.js scenes regardless of this bug, and directly reduces exposure to any intermittent frame-presentation glitch by simply rendering far fewer frames when idle. Added a `needsRender` flag, set by `requestRender()` (wired to `controls`' `'change'` event, which continues to fire throughout an `OrbitControls` damping decay, preserving smooth interaction) - `animate()` only calls `render()`/resets the flag when set. All other call sites that mutate the scene (`loadPreview`, `loadGeometryChunk`, `fitScene`+its callers, `onResize`) already called `render()` directly themselves and are unaffected by this change. Not confirmed to fix the flicker - offered to the user as the next thing to test, both as a possible fix and as a sensible change on its own merits.

**On-demand rendering alone did not fix it either - but got real diagnostic data via live DevTools that pinpointed real (if still-hypothetical) main-thread rendering activity at genuine idle.** User connected Chrome DevTools directly to the running page via `QTWEBENGINE_REMOTE_DEBUGGING=9222` and recorded a Performance timeline starting several minutes after the model had fully loaded and gone stationary (ruling out the initial-load-completion `computeVertexNormals()` stall as a coincidental explanation for the recording's timing). The recording showed: a clear white gap in the `Frames` track (multiple seconds with zero frames produced - hard evidence of a genuine stall, not a subjective impression), immediately preceded by a dense cluster of Main-thread activity. Hovering the longest bars in that cluster showed `uniform3f` (a real `gl.uniform3f()` WebGL call, i.e. genuine `THREE.WebGLRenderer` shader-uniform-setting work, only reachable through an actual `renderer.render()` call) among other entries (`UpdateCounters`, a V8/Blink-internal bookkeeping event, also present but not the dominant signal). Confirmed via direct questioning that no tree/checkbox/3D clicks were made in this session at all (ruling out lingering large multi-material selection-group state, see Step 0's "group count at scale" open risk, as this recording's specific cause).

**Conclusion: `render()` was being called repeatedly at genuine idle, despite the on-demand-rendering gate landing correctly** (verified by re-reading the applied diff - the gate itself has no logic error). The only path that can still trigger `render()` at idle is `controls`' `'change'` event via `requestRender()`. This points at a specific, plausible three.js/`OrbitControls` failure mode: `enableDamping`'s exponential-decay integration can, for certain residual velocity/floating-point conditions, never converge to *exactly* zero - the internal movement-detection threshold keeps reporting "still moving" and re-emits `'change'` indefinitely, which (via `requestRender()`) keeps `needsRender` true forever, defeating the on-demand gate silently (it still renders every frame, just via the event path instead of unconditionally - functionally identical to before that fix, which is exactly consistent with the on-demand change alone not having helped). This is consistent with "starts after several minutes of use" (a real earlier interaction is the ORIGINAL trigger for the oscillation, which then just never damps out) and "persists" (a non-converging oscillation doesn't self-resolve).

**Fix: a time-based circuit breaker, independent of trusting `OrbitControls`' own convergence detection.** Added `lastUserGestureTime`, updated on `pointerdown` (drag start), continuously during an active drag via `pointermove` (so a single drag gesture longer than the settle window doesn't get cut off mid-interaction - tracked via an `isDragging` flag, with `pointerup` listened on `window` rather than just the canvas so a drag ending outside the canvas bounds is still caught correctly, mirroring the existing click-vs-drag pointer handling), and on `wheel` (zoom). In `animate()`, a `'change'`-triggered render is now only actually executed if less than `GESTURE_SETTLE_MS` (2000ms, generously above normal damping settle time) has elapsed since the last real gesture - otherwise the render is unconditionally suppressed regardless of why `'change'` fired, breaking any possible non-converging oscillation at the source rather than trying to fix `OrbitControls`' internal math. Explicit direct `render()` calls elsewhere (initial load, resize, selection/visibility changes) are entirely unaffected by this gate - they call `render()` directly, never through `requestRender()`/`animate()`'s conditional path - so this cannot suppress any legitimate non-camera-driven redraw, including the very first frame during initial load (which happens before any user gesture, but via a direct call, not this gate).

**Status: CONFIRMED FIXED.** User retested (one real camera gesture, then several minutes idle) - the whole-model-vanishes-momentarily flicker at rest no longer occurs. The gesture-settle circuit breaker was the actual fix. Investigation closed.

**Remaining, separate, and much lower-priority: FPS drops/stutter during fast/vigorous camera rotation.** Confirmed with the user this is qualitatively different from the fixed idle flicker - not the whole model vanishing, just frame-rate juddering/lag while actively spinning the camera hard. This is the expected, ordinary cost of real-time rendering ~24,292 elements' worth of geometry under heavy `'change'`-event churn (many renders/second while dragging) on the user's hardware, not a correctness bug - `OrbitControls`' `'change'` event fires at high frequency during a fast drag by design, and each one now legitimately triggers a real render (correctly, since the gesture-settle window is actively open during real interaction). Not investigated further in this session; if it needs addressing, it would be a genuine rendering-performance optimization task (e.g. LOD, frustum culling improvements, or profiling exactly which part of a frame is expensive under load), distinct from anything fixed here, and lower priority per the project's "don't gold-plate beyond what's needed" convention (CLAUDE.md) - left as a known characteristic, not filed as an open task, since the user has not asked for it to be fixed.

## Native viewer: structure tree checkbox rendering unstable/overlapping

User reported the tree's checkboxes render "unstably" - a screenshot showed checkbox indicators appearing to sit mid-text (e.g. between "Access floor type 6" and "/ calcium sulfate") rather than at the start of a row, on some rows but seemingly not others. User clarified the actual cause on inspection: **the "Name" column was overlapping/rendering on top of the "Type" column.**

Root cause: `self.structure_tree` (`native_viewer_app.py`) had never had any column width/resize configuration applied at all since it was first created (`setHeaderLabels(["Type", "Name", "Description"])` was the only header-related call) - Qt's default column-0 width left no room for the checkbox + branch/indent glyphs + column-0 text together, especially for rows whose Type-column text is itself long (e.g. "Access floor type 6") rather than a short generic type label. The Name column's content then rendered immediately adjacent to (visually overlapping) column 0's, making the checkbox appear to sit "inside" the row's text rather than at its start - this depends on the specific Type text length per row, which is why it looked inconsistent/"unstable" across different rows rather than being a uniform, obviously-wrong layout.

Fix: `self.structure_tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)` (explicit, not the default-implied behavior) + fixed initial `setColumnWidth(0, 320)` / `setColumnWidth(1, 260)`, still user-resizable afterward. Deliberately did **not** use `ResizeMode.ResizeToContents` despite it being the more "automatic" fix - that mode recomputes column width on every row insertion, which would reintroduce an O(n) per-item cost risk on a ~24,550-node real tree, the same class of hang this Step already spent significant effort eliminating from the checkbox cascade (see the earlier entries in this section). A fixed generous width, adjustable by the user via normal column-header dragging, avoids that risk entirely for a purely cosmetic fix.

## Native viewer: selection highlight rendered as many different colors instead of one

User's screenshot showed a selected/highlighted region of the model rendering in a rainbow of colors (purple roof, green wall stripes, orange, red doors, etc.) instead of one consistent selection color - expected one solid light-blue highlight, as in typical BIM viewer conventions.

Root cause: `ensureTypeMaterials()`'s `selected` material variant (`native_viewer_app.py`'s `_make_html()`, Step 2) was built as `{{...base, emissive: 0xffaa00, emissiveIntensity: 0.6}}` - it spread the type's own `base` properties (including its `color`), only adding an orange emissive glow on top. A selected red door still rendered fundamentally red (with a faint orange tint), a selected green wall still rendered green, etc. - so a multi-type selection looked like "the model's normal per-type palette, slightly tinted," not a single highlight color.

Checked the legacy (That Open) viewer's own `makeSelectionMaterial()` (`process_ifc_qt_app.py`) for the established convention: it returns a **flat, opaque, solid `#00d5ff`** color, replacing the element's material entirely rather than tinting it. Fixed native's `selected` variant to match exactly: `{{ color: 0x00d5ff, metalness: 0, roughness: 0.6 }}`, deliberately not spreading `...base` (unlike the `transparent`/`hidden` variants, which correctly do keep the type's base appearance) - selection must look identical regardless of the underlying element's IFC type.

**Status: confirmed fixed by the user.** Selection now renders as one consistent color regardless of the underlying element's type.

## Native viewer: checkbox basket did not highlight anything in 3D

User checked a "Windows" group (cascading to all its window children, confirmed visually correct in the tree) but the 3D view showed no highlight at all for the checked elements.

Root cause: `_on_tree_item_changed()` computed `self._checked_entity_ids` (Python-side bookkeeping) but never called `geometry_preview.set_selection(...)` at all - the checkbox basket was wired to update internal state only, with no visual effect. This traces back to an earlier design decision (this section, "checkbox basket" paragraph in the Step 2 entry above) that conflated two different questions: the user had confirmed *visibility action buttons* (Hide/Isolate/Show All/Transparent) stay host-driven-only, with no local buttons in the native window - but that says nothing about whether the checkbox basket should still drive 3D *highlighting*, which is its actual core purpose (visually confirming what's checked), independent of whether any visibility buttons exist to act on it. Checked against the legacy viewer's own equivalent (`_on_structure_item_changed` in `viewer_panel_selection_mixin.py`): it does merge `checked_ids` with the current active-row selection via `_merge_selection_ids` and syncs the *viewer* (highlight) with that merged set, while leaving `_current_structure_entity`/Details untouched - confirming the intended behavior was always "checkbox basket highlights in 3D, just doesn't steal Details focus," not "checkbox basket is purely inert bookkeeping."

Fix: after computing `_checked_entity_ids`, `_on_tree_item_changed` now merges it with the current active row (`_selected_entity_id`, order-preserving, active row first) and calls `geometry_preview.set_selection(merged_ids)` - mirroring legacy's merge pattern. Still does not touch `_selected_entity_id`/`_show_entity`, so Details/active-row focus is unaffected by checking a box, preserving the active-row/checkbox-basket independence from docs/DECISIONS.md #8. Updated `tests/test_native_viewer_selection.py`'s `test_checkbox_does_not_steal_active_row_or_scene_selection` (renamed to `..._but_does_highlight_in_3d`) to assert the corrected expectation.

**Status: confirmed fixed by the user.** Checked elements now highlight in the 3D view.

## 19. Decision: add ruff + mypy, mypy stays informational (not a blocking gate) for now

Decision:

```text
ruff is a blocking CI step (100% clean). mypy runs in CI but with
continue-on-error: true - it is informational, not a merge gate, until its
remaining findings are worked down.
```

Reason:

- First-run `mypy` (lenient config: no `--strict`, `disallow_untyped_defs = false`) surfaced 725 findings. ~85% (617) were `[attr-defined]`/`[has-type]`/`[union-attr]` on the `main_window_*_mixin.py`/`viewer_panel_*_mixin.py` files and on `IfcViewerPanel`/`MainWindow` themselves (`process_ifc_qt_app.py`) - a well-known mypy limitation: it checks a class assembled via multiple inheritance without synthesizing a merged interface across the mixin chain, so each mixin (and the composing class) appears to be "missing" attributes that a sibling mixin or `QWidget`/`QMainWindow` actually provides at runtime. Disabling exactly those three error codes via `[[tool.mypy.overrides]]` for those specific modules brought the count to 168, with every other error class left active.
- Of that 168, a manual pass (not exhaustive) found: real, safe, zero-risk fixes (missing `defaultdict` import in `viewer_panel_tree_mixin.py` - a genuine latent `NameError`, though the method was unreferenced anywhere in the codebase; `list`/`Sequence` invariance on `NativeViewerWindow._set_table_rows`; two pre-existing `try/except ImportError: X = None` optional-Qt-module fallbacks in `viewer_web.py`/`native_viewer_app.py`, a deliberate "stripped build" compatibility pattern, silenced with a targeted `# type: ignore` rather than restructured) - all applied. The rest are three other expected noise sources: PySide6 stub precision (nullable `.layout()`/`QApplication.instance()` getters, `Qt.AlignCenter`/`Qt.Horizontal` enum-alias stub gaps, untyped JSON/IPC payloads); one test file (`tests/test_native_viewer_selection.py`) that substitutes a `_FakeGeometryPreview` test double for the real `GeometryPreviewWidget` - correct at runtime via duck typing, not provable without introducing a `Protocol`; and cross-test-file imports (e.g. `tests/test_excel_roundtrip.py` importing a helper from `tests/test_excel_contract.py`) that resolve fine at pytest-run time (via `conftest.py`'s `sys.path` insertion) but mypy reports as `[import-not-found]` since it doesn't know about that pytest-specific path setup. As of `manufacturer_catalog.json`'s extraction (a later, unrelated change reusing the `tests/test_pipeline_golden.py` fixture builder) the baseline sits at 169, +1 of that same cross-test-import category.
- Mass-fixing 100+ Qt-stub-precision findings, or introducing Protocols to formalize the mixin/test-double interfaces, is real work with its own risk and is not "add a linter" scope - see `docs/PRD_IFC_Manager.md` roadmap discipline (don't let a supporting task balloon into an unplanned redesign).

Implication:

- `ruff check .` failing blocks CI (it is and should stay zero-error - it's cheap to keep clean).
- `mypy` failing does not block CI yet. Treat new mypy findings introduced by a change you're making as real signal worth fixing; don't feel obligated to fix unrelated pre-existing findings just because they're visible in the same run.
- If the native viewer's Qt widget code is touched again in a way that would benefit from real null-safety (the `.layout()`/`QApplication.instance()` findings), fix those specific findings then rather than in a separate dedicated sweep.

Addendum (2026-07-18, Iteration 7 release validation): the "267 vs 169" discrepancy an earlier audit flagged as unexplained was an invocation bug, not code drift - `python -m mypy .` (explicit path argument) overrides `[tool.mypy] files = [...]` and additionally scans `portable/` and `_report_design_pack/` (gitignored build-output/scratch copies that duplicate `scripts/export_ifc_elements_to_xlsx.py` etc. - see the `[tool.mypy]` comment in `pyproject.toml`). CI runs bare `mypy` (no path arg, see `.github/workflows/tests.yml`), which correctly uses `files =` and checks 48 source files, not those copies. Re-run with the correct invocation: **285 errors, 31 files** (up from the documented 169 baseline) - genuine growth from this session's substantial new native-viewer code (materials v2, click picking, cache hardening, buffer growth, classification resolver), not a regression in an unrelated area. Two real, safe fixes were applied while re-baselining (matching this decision's own "fix new findings you introduce" rule): a duplicate `self._checked_entity_ids: list[int] = []` in `NativeViewerWindow.__init__` (harmless but genuinely redundant - pre-existing, unrelated to this session's features, caught only because it was visible in the same pass), and `classifications_by_entity`'s value type corrected from `dict[str, object]` to `dict[str, str]` across `ifc_structure_index.py`/`ifc_backend.py` (matches what is actually ever stored there). The remaining 285 are the same three noise categories #19 already documents (mixin multi-inheritance, PySide6 stub precision, test-double duck typing) plus the same categories now appearing in this session's new files - not re-triaged line-by-line, per this decision's non-blocking policy.

## 20. Decision: destructive Trimble cleanup is opt-in; portable build has a privacy gate

Decision:

```text
hide_trimble_extra_groups (step 11.5/12.5) is OFF by default everywhere:
unchecked in the UI, excluded from bulk "select all", gated behind
--destructive-trimble-cleanup in the process_ifc.py CLI. The processing
report always renders a "Destructive Changes" section (counts per relation
type, or an explicit "none ran" line). build_portable.ps1 never copies
source/, output/, .cache/, CLAUDE.md or internal docs/, stamps the EXE
version from pyproject.toml, and aborts the build on any privacy violation.
```

Reason:

- The step permanently deletes every IFCRELDEFINESBYTYPE, IFCRELASSOCIATESMATERIAL
  and IFCPRESENTATIONLAYERASSIGNMENT. It ran by default (UI checkbox pre-checked,
  CLI unconditional), which was MVP Status P0 blocker #1: silent data loss with no
  per-run consent and no visibility of what was removed.
- The 2026-07-17 external-pilot audit found the portable build shipping ~3.0 GB of
  real client data (source/output IFC + XLSX + derived caches) because
  build_portable.ps1 line 46 explicitly copied source/ and output/, and the EXE had
  no version resource. See reports/EXTERNAL_PILOT_AUDIT_2026-07-17.md.

Implication:

- Single source of truth for destructive steps: process_ifc_ui.DESTRUCTIVE_STEPS +
  step_default_enabled(); processing_report keeps a mirrored literal set so report
  rendering stays UI-import-free. Update both when adding a destructive step.
- Regression guards: tests/test_destructive_step_optin.py and
  tests/test_packaging_privacy.py (static build-script checks always run; portable
  folder checks run when a build exists).
- User-facing distribution docs live in docs/dist/ (QUICK_START, KNOWN_LIMITATIONS,
  RELEASE_NOTES, FEEDBACK_FORM); the synthetic demo model is generated by
  scripts/make_demo_ifc.py into assets/demo/demo_building.ifc and is the only
  IFC allowed inside the portable build.

## 21. Decision: cold-start pipeline - parallel structure/geometry, two-pass priority streaming, one ifcopenshell.open

Decision:

```text
NativeViewerWindow.load_source() starts geometry extraction immediately, in
parallel with the structure snapshot (not after it). stream_geometry() runs
two iterator passes over ONE parsed model object (ifcopenshell.open once,
file object into both geom.iterator calls - never a path string per pass):
visually dominant classes first (PRIORITY_TYPES), everything else second.
The first emitted chunk is capped at FIRST_CHUNK_ELEMENTS=512. The chunk
HTTP server sends files with one read_bytes()+write(); the viewer process
sets sys.setswitchinterval(0.001); the iterator leaves 2 CPU cores free.
JS auto-fits the camera on the FIRST chunk and only re-fits on the final
chunk if the user has not touched the camera. Frozen builds keep runtime
caches in %LOCALAPPDATA%/REVIT-IFC Processor/cache (CACHE_ROOT), never next
to the EXE.
```

Reason (all measured on the two real models, see reports/benchmarks/):

- Sequential structure->geometry cost ~20 s of cold start; geometry began only
  after the snapshot finished.
- A fully saturated CPU + per-1MB-loop GIL handoffs starved chunk downloads:
  one chunk fetch took 29.9 s during extraction vs 0.1 s warm; total cold fetch
  37.8 s -> 1.3 s after the fix set.
- Passing a path string to geom.iterator makes each pass re-parse the whole
  file: the two-pass version initially regressed cold T6 by +24 s until both
  passes shared one parsed model.
- Starting the load inside the window constructor delayed the first paint to
  ~10 s (window must show first; load is deferred one event-loop turn).
- Result: cold first-geometry 55.7->35.6 s (AR 370 MB) and 51.6->28.3 s
  (KR 180 MB); cold full load 100.3->74.7 s / 110.9->100.6 s; warm unchanged
  (3.9-6.9 s first geometry); 60 FPS and draw calls unchanged.

Implication:

- Residual cold-T3 floor is ifcopenshell.open() itself (~20-27 s on these
  models) running in parallel with the structure parse - do not chase it by
  benchmarking alternate parsers without an owner decision.
- priority_types=[] restores single-pass file-order extraction (used by the
  equivalence regression test).
- Cached chunk replay preserves the priority order automatically (manifest
  stores chunk order).

## 22. Decision: click picking uses per-entity AABB acceleration, not full-mesh THREE.Raycaster

Decision:

```text
resolveClickEntity() no longer calls THREE.Raycaster.intersectObjects() over
the merged type meshes. Picking is: ray-vs-AABB over per-entity bounds
(built incrementally in appendChunkGroup from chunk-local arrays), candidates
sorted by ray-entry distance, exact ray-vs-triangle only inside the nearest
candidates' index ranges with early termination. Hidden entities are skipped
at the AABB stage. The full-scan path is kept only as the benchmark baseline
(resolveClickEntityFullScan).
```

Reason (measured, hit-targeted probe over 18 on-building points per model):

- THREE's Mesh.raycast walks EVERY triangle of every merged mesh the ray's
  bounding volume touches. On the 36M-triangle structural model a click ON
  the building cost 2539 ms avg / 2704 ms max (the reported "1-2 s per
  selection"); on the 7.8M-triangle AR model 527 ms avg.
- Accelerated picking on the same points: 7.8 ms avg / 32 ms max (KR) and
  3.3 ms avg / 6.7 ms max (AR); 0 result mismatches vs the reference
  implementation across all probe points on both models.
- The rest of the click path was already fast: Python _apply_selection
  0.2 ms; JS set_selection overlay rebuild 14-34 ms. Full click-to-highlight
  is now well under the 100-200 ms budget.

Implication:

- entityBounds (per-range Float32Array(6), aligned with entityRanges) is now
  part of the type buffer contract; bounds are computed from chunk-LOCAL
  indices before rebase - keep that invariant if the merge code changes.
- All type meshes share the parent group's pure-rotation transform, so
  local-space ray distances are comparable across meshes; introducing
  per-mesh scale would break the candidate ordering assumption.
- The benchmark click probe (grid + hit-targeted points + full-scan sample +
  mismatch check + end-to-end reportElementClick round-trip) lives in
  benchRunProbes and must keep passing with 0 mismatches.

## 23. Decision: native viewer renders real IFC material colors (bucket keys), flat shading, Trimble-like lighting

Date: 2026-07-17.

Context: user comparison against Trimble Connect showed the native viewer's
picture was wrong in three independent ways: (1) colors came from a hardcoded
per-IFC-type palette (bright green walls, purple beams) instead of the model's
actual surface styles; (2) welded-vertex smooth normals blurred box edges into
one flat blob, killing face definition; (3) lighting (hemisphere 1.8 + ambient
0.65 + one directional 2.2) flooded every face with near-equal light. On top of
that, "Zoom In" flew to the wrong point (boundsForIds fed mesh-LOCAL Z-up
coordinates straight into the WORLD-space camera target - Y/Z swapped) and
framed only the first selected id.

Decision (stream format v2, CHUNK_FORMAT_VERSION = 2):

- Geometry groups are now material buckets keyed "TYPE|#rrggbb|a.aa"
  (diffuse color + alpha from the iterator's surface styles,
  apply-default-materials fills the rest). The binary IFCG layout is
  unchanged - only the group-name string carries more information, so
  serializer/parser/cache plumbing did not change shape. Old caches are
  invalidated via the chunk_format_version manifest field (single source:
  native_geometry_stream.CHUNK_FORMAT_VERSION).
- Multi-material elements (window frame + glazing) are split per material id
  (material_ids_buffer, int32 per triangle) with vertex compaction; an entity
  can therefore span several buckets - the JS side maps id -> [bucket, ...]
  (entityBucketsById) instead of id -> type.
- The SWIG wrapper exposes colour components as properties OR zero-arg
  methods depending on version - _float_component() accepts both. float() on
  a bound method silently sent every element to the palette fallback.
- All materials use flatShading: true (shader-derived face normals). This
  removed computeVertexNormals() entirely - including the multi-second final
  pass over the whole buffer - and with it the unlit "loading" material
  phase: chunks are lit correctly from the first frame.
- Buckets with alpha < 1 render transparent with depthWrite: false - real
  glass from IFC styles, replacing the old "make all IFCWINDOW 35% opaque"
  hack (kept only as fallback for style-less windows).
- Lighting: hemisphere 0.9 + ambient 0.25 + key 1.5 + fill 0.55 so face
  orientation visibly changes brightness.
- Zoom In: boundsForIds now unions per-entity AABBs (the click-picking
  acceleration structure) transformed through mesh.matrixWorld into world
  space, and fitBounds uses FOV-based distance - correct framing at any
  element size. Python passes the whole expanded selection, not [:1].
- Element/Assembly selection-mode toggle added to the native viewer window
  (reuses collect_structure_selection_ids(selection_mode=...) unchanged).

Implication: draw-call count scales with distinct (type, color) buckets, not
IFC types - dozens to low hundreds on real models, still far below per-element
meshes. Any future change to bucket keys must bump CHUNK_FORMAT_VERSION or
cached models will render stale.

## 24. Decision: geometry cache hardening - content fingerprint, LRU size budget, user-facing clear

Date: 2026-07-17 (Iteration 4 of the external-pilot plan).

Context: the geometry chunk cache validated source identity by path + size +
mtime_ns only. A model synced over the old file with preserved timestamps
(robocopy /COPY, rsync -t - the normal way coordination models are exchanged)
would serve stale geometry silently. The cache also grew without bound
(hundreds of MB to GB per model), and users had no way to reclaim the space.

Decision:

- Manifest validation additionally checks a content fingerprint: sha256 over
  file size + first 1 MB + last 1 MB. Deliberately NOT a full-file hash - that
  would cost seconds of I/O on every warm load; the STEP header (export
  timestamp) lives in the head sample and entity ids shift on any re-export,
  so head+tail+size discriminates real-world re-exports reliably. A mid-file-
  only binary edit that preserves size, mtime AND both samples would evade it;
  that is not a scenario STEP files produce.
- The cache dir key stays PATH-based (sha1 of resolved path), NOT
  content-based. Content-keyed dirs would make benchmark bench-copies hit the
  cache, destroying the guaranteed-cold-run methodology (DECISIONS #16), and
  offer little in return since the manifest now carries the fingerprint.
- LRU eviction: every model dir's manifest mtime is touched on cache hit;
  after each completed extraction the worker prunes least-recently-used model
  dirs (manifest-less/incomplete dirs first) until the root is within a
  10 GB default budget (override: IFC_VIEWER_GEOMETRY_CACHE_LIMIT_MB env
  var). The prune root derives from chunk_dir.parent so tests never touch the
  real user cache; the in-flight model is never evicted.
- "Clear Cache" button in the native viewer window deletes all geometry
  chunks + structure snapshots (derived, regenerable data), reports MB freed,
  and refuses to run while a snapshot/extraction thread is writing.

## 25. Decision: amortized-growth chunk buffers; manual Quality/Performance render profile

Date: 2026-07-17 (Iteration 5 of the external-pilot plan).

Context: appendChunkGroup() (native_viewer_template.html) allocated an
exact-fit Float32Array/Uint32Array and copied the ENTIRE accumulated buffer
plus the new chunk's data on every single chunk - O(total accumulated size)
copy work per chunk, i.e. O(n * chunkCount) overall for any IFC type spread
across multiple chunks. This was a real, measurable cost on the ~36M-triangle
structural model (16 chunks) on top of the merge/GPU-upload time already
counted in js_merge_render_ms_total.

Decision:
- Each type buffer now keeps a separate growable backing array
  (vertsRaw/indicesRaw) sized with amortized doubling (like a Vec/ArrayList) -
  reallocation (and copying the OLD portion) only happens when capacity is
  exceeded, not on every append. buf.verts/buf.indices remain zero-copy
  subarray VIEWs sized to the actually-used length, so every existing
  consumer (rebuildTypeMesh, boundsForIds, click picking, selection overlay)
  is unchanged - only appendChunkGroup and ensureTypeBuffer changed shape.
- Added a manual Quality/Performance render-profile toggle
  (GeometryPreviewWidget.render_profile_button, window.__setRenderProfile):
  Quality (default, unchanged behavior) uses native devicePixelRatio;
  Performance caps it at 1 device pixel, cutting fragment-shader fill cost
  roughly with devicePixelRatio^2 on HiDPI displays. Deliberately a manual
  toggle, not an automatic "detect weak GPU" heuristic - unreliable from
  inside a sandboxed renderer process, and a manual choice is honest about
  the trade-off. The chosen profile persists across renderer restarts
  (GeometryPreviewWidget._render_profile) and is re-applied as soon as the
  page becomes ready (_probe_renderer_ready's ready branch), not just once at
  construction.

Bug found and fixed while landing this (near-miss worth recording): the
initial implementation called `applyRenderProfile()` unconditionally at
module top level right after defining it, and that function calls
`requestRender()`, which references the module-level `let needsRender`
binding declared much further down the file (near `animate()`). `let`/`const`
bindings are NOT hoisted with a value the way function declarations are -
referencing one before its own declaration line has executed throws
`ReferenceError: Cannot access 'needsRender' before initialization`. Because
this happened during synchronous module evaluation, the WHOLE script aborted
right there: everything after that point (including the `window.__*`
function exports the Python side polls for) never ran, so the renderer page
never reported ready and geometry silently never loaded - structure/tree
loading (unrelated JS) looked completely normal, which made this look like a
hang rather than a crash. The GUI benchmark caught it immediately (chunk_count
stuck at 0, first_chunk never emitted, run timed out) on both real models,
cold and warm; a quick reproduction on the tiny synthetic demo IFC confirmed
the exact failure mode before the fix and its absence after. Fix: moved the
`let needsRender = true;` declaration up next to the render-profile block, so
it exists before the top-level call that transitively references it.
Takeaway: any code added to this template that calls a function unconditionally
at module top level must be checked against every `let`/`const` it transitively
touches, not just against straightforward hoisting of function declarations -
plain `node --check` (syntax only) does not catch this class of bug, only
actually running the module (or, as used here, running the real Qt app end to
end with bench logging) does.

## 26. Decision: real IFC classification associations in the Classification details tab

Date: 2026-07-18 (Iteration 6 of the external-pilot plan).

Context: `docs/MVP_SCOPE.md` #10 requires reviewing element info "including...
classifications where available", and `docs/dist/KNOWN_LIMITATIONS.md`
already documented this as a known gap. The Classification tab
(`IfcStructureIndex.classification_rows`) was a placeholder that duplicated
identity fields (Entity ID, IFC Class, Name, ObjectType, PredefinedType, Tag,
GlobalId, Description) already shown on the Properties tab - no
IfcRelAssociatesClassification data was ever read. (Separately: lazy tree
loading - roots first, children on expand via `_populate_tree_children`/
`_on_structure_item_expanded` - and on-demand Psets - `DetailRowsWorker`,
cached per entity via `_detail_cache` - were both already implemented in an
earlier session before this iteration; this decision covers only the
classification gap that was genuinely still open.)

Decision:
- `IfcRelAssociatesClassification` has the same RelatedObjects-list-plus-
  trailing-single-ref shape as `IfcRelDefinesByProperties` (which
  `IfcProcessor._pset_related_objects()` already parses) - added
  `IfcProcessor._classification_related_objects()` as a direct mirror, plus a
  shared resolver `resolve_classification_target()`/`classification_associations()`
  in `ifc_structure_index.py` (same "shared display helper" convention as
  `display_name`/`entity_description`/`property_display_value`, used by both
  the live-processor path and `ifc_backend.build_snapshot()`).
- The resolver walks one hop from `IfcClassificationReference` to its
  `ReferencedSource` (`IfcClassification`) to recover a system label,
  degrading gracefully (never raising) on any unexpected shape - this is
  best-effort informational display, not validation. Verified against the
  real ~388 MB AR validation model (279 elements carry real classification
  data, CSI/Uniformat associations resolved correctly: e.g. entity #161232 ->
  Code "C1020"). The System label is read from the `IfcClassification`'s
  `Source` field specifically because it is schema-position-guaranteed
  (index 0 regardless of which later optional fields are set as strings vs
  `$`); on this real file that yields the publisher's full name ("CSI
  (Construction Specifications Institute)") rather than the shorter
  "Uniformat" - a cosmetic verbosity trade-off documented in
  `KNOWN_LIMITATIONS.md`, not a data-loss bug.
- Snapshot schema bumped to `ifc-structure-snapshot-v4`
  (`classifications_by_entity`, same shape/loading pattern as
  `psets_by_entity`) - stale v3 caches are regenerated automatically via the
  existing schema-mismatch check.
- GlobalId (also required by MVP_SCOPE #10) had its only call site removed
  along with the old placeholder rows and was about to become fully
  undisplayed anywhere in the Details panel - moved into Properties >
  General Attributes instead of being dropped.

## 27. Decision: Phase 2 (BCF, IDS, duplicate analysis, multi-IFC, merge) is planned, not scheduled; Phase A may run parallel to editing

Date: 2026-07-18 (product-directed planning).

Context: the product owner asked to plan five post-MVP capabilities - BCF, IDS
conformance, duplicate/overlap analysis, multi-IFC load, and merge-to-one. All
five are excluded from the frozen MVP (`docs/MVP_SCOPE.md`) and were parked
"Later" in `docs/TASKS.md`. `DECISIONS.md` #14 sequenced them strictly after the
native viewer proves navigation/selection/**editing** parity. Nav/selection/
inspection parity is now proven (Iterations 1-7); editing (Step 3) is not
started.

Decision:
- A planning document was written: `docs/POST_MVP_PHASE2_ROADMAP.md` (dependency
  logic, reuse map, phasing A/B/C, per-feature technical logic, acceptance,
  risks). This is **planning only** - no implementation, no MVP-scope change.
- **Proposed re-sequencing of #14's blanket rule:** Phase A (duplicate detection,
  IDS, BCF) is single-model and read-only/collaboration-only, depends only on
  navigation/selection parity (achieved), and has no technical dependency on
  editing - so it may proceed **in parallel with** native-viewer editing (Step 3)
  rather than strictly after it. Phase B (multi-IFC infra) and Phase C (merge,
  authoring) stay after editing as #14 intended. This is a proposal to the
  product owner, not a unilateral override of #14; scheduling any phase is a
  separate go decision.
- **Two open forks recorded, not decided here:**
  - D1 (IDS/BCF engine): adopt `ifctester` + BCF library (new bundled deps,
    portable-size impact; none installed today) vs. hand-roll against our index.
    Lean: adopt behind an adapter (read-only, no pipeline-mutation risk).
  - D2 (merge engine): extend manual STEP vs. `ifcpatch` in the isolated process.
    Lean: ifcopenshell-based merge, but it would be the first **authoring** use of
    ifcopenshell and MUST get its own DECISIONS entry with data-safety guardrails
    if chosen.
- Guardrails unchanged: data safety (no source overwrite, no silent loss, every
  op reports), manual-STEP-vs-ifcopenshell boundary, process isolation, and the
  MVP change-control rule all continue to apply.

Implication: `docs/TASKS.md` P2 rows now point at the Phase-2 roadmap for the
detailed logic; none of them move out of "Later" without a deliberate
`MVP_SCOPE.md` edit.

## 28. Decision: D1/D2 accepted - adopt ifctester+BCF libraries; ifcopenshell becomes an authoring engine for merge ONLY, with guardrails

Date: 2026-07-18 (product owner accepted the D1/D2 recommendations from #27).

**D1 (IDS/BCF engine) - ACCEPTED.** Adopt buildingSMART `ifctester` for IDS
conformance and a BCF library (`bcf-client` / `ifcopenshell.bcf`) for BCF
import/export, both behind a thin adapter in the isolated viewer/analysis
process. Rationale: read-only (IDS) / collaboration-only (BCF), so no risk to the
cleanup-output or the manual-STEP pipeline; reimplementing IDS semantics or BCF
schema by hand is high-effort and error-prone. These are new bundled dependencies
(not installed today) - confirm portable-size and licensing impact when Phase A is
scheduled, before committing the build change.

**D2 (merge engine) - ACCEPTED with guardrails.** Merge N IFC -> 1 IFC uses
ifcopenshell (`ifcpatch` MergeProject or equivalent) in the isolated process.
This is the **first authoring use of ifcopenshell in this project** and is the
reason it gets its own entry. It does NOT relax `DECISIONS.md` #14: the core
14-step cleanup pipeline (`process_ifc.py`) stays manual STEP parsing; merge is a
**separate authoring operation**, not a pipeline step, not folded into cleanup.

Guardrails that bind any merge implementation (non-negotiable):
- Output IFC never overwrites any source file (existing project invariant).
- No silent data loss and no silent reconciliation: GlobalId collisions are
  **reported, not auto-resolved** (kept-both by default, since they are distinct
  elements); unit conversions and spatial-root reconciliation choices are
  reported.
- Every merge produces a full report (provenance per element / which source it
  came from, STEP-id remap summary, GlobalId collisions, unit conversions) in the
  same `.report.json/.md` style as the pipeline and destructive-step reports
  (`processing_report.py`).
- Deterministic output for the same inputs.
- Runs in the isolated process (crash safety), never the main UI process.
- Merge is gated behind Phase B (multi-IFC infra) and after native-viewer editing,
  per the phasing in `docs/POST_MVP_PHASE2_ROADMAP.md` - it is the highest-risk,
  last item, not an early win.

Verification bar before any merge release: golden test on synthetic multi-file
fixtures (id-collision, GlobalId-collision, unit-mismatch, spatial-root cases) +
a real multi-model check.

Implication: `docs/POST_MVP_PHASE2_ROADMAP.md` §7 D1/D2 are now decided; the
single project-wide roadmap is `docs/ROADMAP.md`.
