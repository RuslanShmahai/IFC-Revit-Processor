# TASKS

This file defines current implementation priorities. It prevents the roadmap from being treated as one large task list.

## Status legend

- `Todo` - not started.
- `In progress` - partially implemented or being actively refined.
- `Done` - implemented and should be protected from regressions.
- `Blocked` - needs decision or missing dependency.
- `Later` - deliberately not part of the current release.

## P0 - Current focus

| Area | Task | Status | Notes |
|---|---|---|---|
| Product | Keep positioning focused on IFC cleanup before coordination | Done | Do not reposition as generic BIM platform. |
| Core | Verify configured IFC processing pipeline on real sample IFC files | In progress | Small IFC smoke test passed; first production IFC processing/report-generation pass completed; viewer/spatial/Trimble QA still requires manual validation. |
| Core | Preserve one-file processing workflow | In progress | Source IFC -> Output IFC. |
| Spatial | Support storey reassignment by `Level` | In progress | Must remain user-selectable. |
| Spatial | Support storey reassignment by `IfcSpatialContainer.Level` | In progress | Must remain user-selectable. |
| Spatial | Manual rename of Project / Building / Site | In progress | TODO/VERIFY on real models; empty override should fallback to automatic logic. |
| Psets | Scan visible Psets and parameters from selected IFC | In progress | TODO/VERIFY on real models; needed before filtering. |
| Psets | Protect critical Psets from accidental disabling | In progress | TODO/VERIFY on real models; locked critical Psets already exist in the UI. |
| Excel | Export all elements with stable STEP ID | Done | Follows `EXCEL_CONTRACT.md`. |
| Excel | Import values by STEP ID, never by row index | Done | Rows are matched by `STEP ID`. |
| Excel | Treat blank cells as no change | Done | Covered by Excel contract tests. `<CLEAR>` remains the explicit clear token. |
| Viewer | Keep tree <-> viewer selection sync stable | Done | Protect feedback-loop fixes. |
| Viewer | Keep checkbox multi-selection independent from active row/details | Done | BIMVision-like behavior. |
| Viewer | Show Pset data in Properties through relations indexer | Done | Do not expect `getItemsData` to return Psets directly. |
| Viewer | Fix z-fighting (rebar bleeding through solid elements) | Done | Root cause was missing `logarithmicDepthBuffer`, not near/far tuning. See `DECISIONS.md` #10. Manually confirmed fixed. |
| Viewer | Fix grid default-visibility toggle | Done | Wrong API (`grid.visible`) and wrong lookup key (`world` vs `world.uuid`). See `DECISIONS.md` #11. Manually confirmed fixed. |
| Viewer | Ctrl+click / Shift+click multi-selection in structure tree | Done | Explorer-style, independent from checkbox basket. |
| QA | Add processing/export/import reports | Partial | Minimal Excel import JSON/MD report exists; minimal Excel export JSON/MD report exists; Qt processing worker writes `.report.json` and `.report.md`; existing `.report.txt` is preserved; UI report summary / in-app report viewer still need consistency. |
| Build | Keep portable build reproducible | In progress | `build_portable.ps1 -Clean`; VERIFY on a clean target machine. Native viewer adds `ifcopenshell`/`shapely`/`lark`/`isodate` as new bundled deps. |
| Viewer | Native viewer: spike `ifcopenshell.geom.iterator` throughput/memory on a real ~388 MB / ~3.6M-entity model | Done | Default `opencascade` kernel: ~600s. `hybrid-cgal-simple-opencascade` kernel: ~25s for the same 24,292 elements - use this kernel explicitly. `cache-shapes=True` + multithreading segfaults, avoid. See `DECISIONS.md` #14 spike result. |
| Viewer | Native viewer: streaming full-model geometry pipeline | Done - confirmed on real model | `native_geometry_stream.py` (extraction+grouping+binary serialization), `native_viewer_app.py` (HTTP-served streaming worker), `_make_html()` (fetch+ArrayBuffer JS parser, merged per-type geometry, logarithmicDepthBuffer, Z-up->Y-up rotation, real-world scale via `convert-back-units`, type-based glass transparency approximation). End-to-end manual QA on real 388 MB model (`Кіпр_1_Р_АР_High.ifc`, 24,292 elements) confirmed full load, correct orientation/scale, glass rendering translucent. Not yet storey-ordered (type-ordered only) - deferred, extraction is already fast enough that this optimization wasn't necessary for Step 1. Known gap: glass transparency is IFC-type-based (`IFCWINDOW`), not real per-element material/style - future work if this proves insufficient. |
| Viewer | Native viewer: port selection/visibility state machine from legacy viewer | Done - confirmed on real model | `ifc_visibility.collect_structure_selection_ids` reused unchanged for assembly-aware expansion; checkbox basket + Ctrl/Shift multi-select reimplemented natively (Qt `ExtendedSelection` + a small ported tri-state cascade from `viewer_panel_tree_mixin.py`), not ported line-for-line - see `DECISIONS.md` #18 for why. Echo-window replaced with `blockSignals()` guards at the single tree widget's programmatic-mutation points, not the legacy time-window mechanism - see `DECISIONS.md` #18. Checkbox basket confirmed to correctly highlight in 3D (merged with active row) after an initial gap was found and fixed. |
| Viewer | Native viewer: implement real `set_visibility` (currently a stub) | Done - confirmed on real model | `native_viewer_app.py` (`handle_command`, `GeometryPreviewWidget.set_visibility`) + `_make_html()`'s `__setVisibility`/`applyRenderState` (draw-groups over `entityRanges`, no buffer rebuild). Host stays the only actor with visibility UI (Hide/Isolate/Show All/Transparent) - native subprocess only executes. |
| Viewer | Native viewer: full-list `set_selection` (currently only first id) | Done - confirmed on real model | `native_viewer_app.py` (`_apply_selection` applies the full id list, not `ids[0]`). Fixed a real regression found in the same pass: selecting anything in the native tree used to call the old single-entity capped-preview reload path, destroying the fully-streamed model - see `DECISIONS.md` #18. Selection highlight is a flat solid `#00d5ff`, matching the legacy viewer, not a tint of the element's own type color (also fixed after initial QA). |
| Viewer | Native viewer: click-to-select in the 3D view | Done - confirmed on real model | `THREE.Raycaster` + `entityRanges` binary search (Step 1 scaffolding) in `_make_html()`; `ViewerBridge`/`QWebChannel` reused unchanged from `viewer_web.py` to report back to Python. Click-to-deselect (empty-space click) included. Click vs. camera-drag disambiguation (`pointerdown`/`pointerup` + movement threshold, not a plain `'click'` listener) was needed and fixed after initial QA. |
| Viewer | Native viewer: tree checkboxes hang on large subtrees | Done - confirmed fixed | Checkbox cascade (`_set_checkbox_subtree_state`, `_update_checkbox_parent_state`, `_collect_checked_entity_ids`) did unconditional O(n) Qt calls across the ~24,550-node real tree, tripping Windows' `ApplicationHang` watchdog. Fixed with periodic `QApplication.processEvents()` yielding + early-exit tri-state logic + tree temporarily disabled during the cascade. See `DECISIONS.md` #18. |
| Viewer | Native viewer: tree column widths / checkbox rendering | Done - confirmed fixed | `structure_tree` never had column width configuration, so the Name column overlapped Type on rows with long Type text, making checkboxes appear to render mid-text. Fixed with explicit `Interactive`-mode column widths (not `ResizeToContents`, which would reintroduce the O(n)-per-insert hang risk on this tree size). See `DECISIONS.md` #18. |
| Viewer | Native viewer: 3D view flickers/stutters at rest | Done - confirmed fixed | Root cause found via live Chrome DevTools Performance recording: `OrbitControls` damping (`enableDamping`) could fail to converge to exactly zero, keeping `'change'` (and thus render()) firing forever after any real camera gesture. Fixed with a time-based circuit breaker (`GESTURE_SETTLE_MS`, `native_viewer_app.py`'s `_make_html()`) that suppresses `'change'`-triggered renders once well past the last real pointer/wheel gesture. See `DECISIONS.md` #18. Not related to z-fighting/depth-buffer as originally suspected. Separately, FPS stutter during fast active rotation remains (expected real-time-rendering cost at ~24k elements, not a bug - not filed as a task). |

## P1 - Next

| Area | Task | Status | Notes |
|---|---|---|---|
| Viewer | Strengthen selected element visual highlight | Todo | Outline/material/multi-selection feedback. |
| Viewer | BIM Vision-like assembly tree behavior for Element Assemblies | Done | Assemblies are expandable under storeys, selection sync is preserved, and child elements remain reachable. |
| Viewer | Add Hide / Isolate / Show All / Transparent actions | Done | Buttons and controller wired and manually confirmed. `Transparent` is cosmetic-only (does not disable depth-write, library limitation) - see `DECISIONS.md` #12; use `Hide` to see behind/inside an element. |
| Viewer | Tune zoom-to-selection on large real IFC files | Todo | Especially structural models. |
| Performance | Cache resolved local/global IDs | Todo | Reduce repeated viewer metadata reads. |
| Psets | Add project/profile-specific visibility presets | Todo | Later than core Pset filtering. |
| UX | Improve report visibility near output file | Todo | User should know what changed. |
| Docs | Keep README short and docs separated by role | Done | Do not re-merge documents. |
| Viewer | Native viewer: attribute/Pset live editing (session + explicit Save) | Todo | Reuse `IfcProcessor.modify()`/`add()` and Excel-import mutation patterns; see `DECISIONS.md` #14. |
| Viewer | Native viewer: structural editing (reassign storey, assembly grouping/regrouping) | Todo | Reuse `reassign_storeys()`/`create_assemblies()` mechanics from `process_ifc.py`. |
| Viewer | Native viewer: incremental `IfcStructureIndex` updates after edits | Todo | Avoid full snapshot rebuild per edit on large models. |
| Docs | Shared edit-policy module (protected fields, clear semantics) reused by Excel import and native-viewer editing | Todo | Do not diverge into two rule sets; see `EXCEL_CONTRACT.md`. |

## P2 - Later

| Area | Task | Status | Notes |
|---|---|---|---|
| Viewer | Coloring by parameter with legend | Later | Needs stable selection/properties first. |
| Viewer | Multi-IFC session | Later | Confirmed future scope (no longer permanently excluded) - sequenced after native viewer parity + editing. See `DECISIONS.md` #14. |
| Viewer | Model comparison | Later | Depends on multi-IFC. |
| Viewer | Legacy embedded (That Open/Fragments) viewer retirement | Later | Only after native viewer reaches parity + editing is proven stable. |
| Viewer | Cross-process native-viewer window embedding into main app window | Later | Deferred spike; process isolation is a deliberate crash-safety property, in tension with easy embedding. See `DECISIONS.md` #14. |
| Workflow | BCF issue workflow | Later | Confirmed future scope - sequenced after native viewer parity + editing. See `DECISIONS.md` #14. |
| Validation | IDS (Information Delivery Specification) validation | Later | Confirmed future scope, entirely new - sequenced after native viewer parity + editing. See `DECISIONS.md` #14. |
| Platform | Cloud/SaaS workflow | Later | Not part of desktop MVP. |
| Processing | Batch folder processing | Later | Explicitly out of first release. |

## Rules for adding tasks

- Every task must have an area, status, and priority.
- Roadmap ideas must go to P2/Later unless explicitly promoted.
- A task that touches Excel must reference `EXCEL_CONTRACT.md`.
- A task that touches viewer selection must reference `DECISIONS.md`.
- A task that changes validation rules must reference `IFC_RULES.md`.
