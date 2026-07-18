# TASKS

Single project-wide roadmap (the whole arc, all phases): [`docs/ROADMAP.md`](./ROADMAP.md).
This file defines current implementation priorities. It prevents the roadmap from being treated as one large task list.

Active viewer hardening roadmap: [`docs/audit/VIEWER_7_10_ROADMAP.md`](./audit/VIEWER_7_10_ROADMAP.md).
The work is intentionally split into one-pass sprints so each iteration ends in code, tests, and a graph update.

**External-pilot readiness pass (2026-07-17..18, Iterations 1-7).** A seven-iteration
release-hardening + performance pass completed. Consolidated results live in
[`reports/EXTERNAL_PILOT_READINESS_REPORT_2026-07-18.md`](../reports/EXTERNAL_PILOT_READINESS_REPORT_2026-07-18.md)
(GO/NO-GO), [`reports/PERFORMANCE_BENCHMARK_REPORT_2026-07-18.md`](../reports/PERFORMANCE_BENCHMARK_REPORT_2026-07-18.md)
(before/after on both real models), and [`reports/RELEASE_CHECKLIST_2026-07-18.md`](../reports/RELEASE_CHECKLIST_2026-07-18.md)
(per-item test-checklist status). Technical decisions from this pass are `DECISIONS.md` #20-#26.
Verdict: **conditional GO** - remaining blockers are all environment/coordination items the
build cannot close itself (real IFC2x3 file, clean-machine test, Trimble Connect account,
manual visual/UI acceptance), not open engineering work. Automated gate: 121 tests pass, ruff clean.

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
| Release | External-pilot hardening: privacy gate, versioned EXE, opt-in destructive step, demo IFC + dist docs | Done | Iterations 1-2. Portable rebuilt 2026-07-18, privacy gate 7/7. `DECISIONS.md` #20. |
| Release | Confirm full IFC4 viewer path on the real production model (load, select, hide/isolate, zoom) end to end | Done | Iterations 3-7, both real IFC4 models (370 MB / 24k elements, 55k-element structural) benchmarked cold+warm with a real Qt/WebEngine process. |
| Release | Real IFC2x3 file through the full workflow | Blocked | No real IFC2x3 file available - all three validation files are IFC4. Subtype filtering verified on a synthetic IFC2x3 fixture. Needs a real file from the user, or explicit IFC4-only pilot scope. |
| Release | Clean-Windows-machine build test | Blocked | Requires a second machine without the dev environment. |
| Release | Manual UI + visual-graphics acceptance pass | Todo | Colors/lighting "Trimble-like" and standard button/tooltip behavior need a human at the GUI; not machine-verifiable here. |
| Core | Verify configured IFC processing pipeline on real sample IFC files | In progress | Pipeline proven by golden test (all 14 steps + controlled failure) and two real IFC4 files; viewer path now confirmed on the same real models. Manual Excel-through-UI pass on real models and Trimble Connect upload still pending. |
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
| Viewer | Native viewer: cold-start latency (double parse, GIL-starved chunk fetch, streaming order) | Done | Iteration 3. Parallel structure/geometry start, single `ifcopenshell.open()` shared by both priority-streaming passes, GIL-starvation fix in the chunk HTTP server. Cold T3 (first geometry) AR 64->39s, KR 52->32s. `DECISIONS.md` #21. |
| Viewer | Native viewer: click-to-select latency (user P0: "1-2s per click") | Done - measured | Iteration 4a. `THREE.Raycaster` full-mesh scan replaced by per-entity AABB picking. KR 2539ms -> 7.8ms, AR 527ms -> 3.3ms, 0 mismatches vs the reference scan. Full click->highlight <60ms. `DECISIONS.md` #22. |
| Viewer | Native viewer: real IFC material colors, flat shading, Trimble-like lighting | Done | Iteration 4b. Geometry buckets keyed `TYPE\|#rrggbb\|a.aa` from IFC surface styles (stream format v2, `CHUNK_FORMAT_VERSION=2`); flat shading removed the multi-second `computeVertexNormals()` pass; real glass from style alpha. `DECISIONS.md` #23. Visual "looks like Trimble Connect" acceptance still needs a human (see Release row above). |
| Viewer | Native viewer: Zoom In frames the active selection correctly | Done | Iteration 4b. Fixed a real bug: `boundsForIds` fed mesh-local Z-up coords straight into the world-space camera target (Y/Z swapped, "zoom to nowhere"); now unions per-entity AABBs through `matrixWorld` with FOV-based distance, and frames the whole expanded selection, not `ids[0]`. `DECISIONS.md` #23. |
| Viewer | Native viewer: Element/Assembly selection-mode toggle | Done | Iteration 4b. Reuses `collect_structure_selection_ids(selection_mode=...)` unchanged; applies to the active selection immediately. |
| Viewer | Native viewer: geometry cache hardening (content fingerprint, LRU, user clear) | Done | Iteration 4. sha256 head+tail+size fingerprint (catches same-size/mtime re-syncs), 10 GB LRU eviction, "Clear Cache" button. `DECISIONS.md` #24. |
| Viewer | Native viewer: amortized chunk-buffer merge + Quality/Performance profile | Done | Iteration 5. Growable backing arrays removed O(n*chunks) copy work (warm merge KR -17%); manual pixel-ratio profile. A TDZ regression that silently broke geometry loading was caught by the GUI benchmark and fixed in the same pass. `DECISIONS.md` #25. |
| Viewer | Native viewer: real IFC classification associations in the Classification tab | Done | Iteration 6. `IfcRelAssociatesClassification` resolved (system/code/name), snapshot schema v4. Verified on the real AR model (279 elements with classification). `DECISIONS.md` #26. Satisfies frozen MVP capability #10 (classifications). |
| Viewer | Native viewer: Element Assembly expands to its real member elements in the tree | Done | `_structure_expandable_children` only let spatial types / nested sub-assemblies through, so assemblies looked permanently childless. Now assembly members (any product type via `IfcRelAggregates`) are shown. Regression test + verified on the real KR model (assembly -> real `IfcMember` children). |

## P1 - Next

| Area | Task | Status | Notes |
|---|---|---|---|
| Viewer | Strengthen selected element visual highlight | Done | Flat solid `#00d5ff` overlay, consistent regardless of underlying IFC type; multi-id selection supported. `DECISIONS.md` #18. |
| Viewer | BIM Vision-like assembly tree behavior for Element Assemblies | Done | Assemblies expand under storeys to their real member elements (fixed 2026-07-18), selection sync preserved. |
| Viewer | Add Hide / Isolate / Show All / Transparent actions | Done | Buttons and controller wired and manually confirmed. In the NATIVE viewer `Transparent` shows geometry behind the element (real style alpha, depth-write off); in the legacy embedded viewer it stays cosmetic-only (library limitation) - see `DECISIONS.md` #12/#23. |
| Viewer | Tune zoom-to-selection on large real IFC files | Done | Iteration 4b - world-space AABB union + FOV-based distance, correct at any element size; frames the whole selection. `DECISIONS.md` #23. |
| Performance | Cache resolved local/global IDs | Done | Geometry chunk cache + structure snapshot cache both persistent, fingerprinted, LRU-evicted; details cached per `entity_id + tab`. Iterations 4/6. |
| Psets | Add project/profile-specific visibility presets | Todo | Later than core Pset filtering. |
| UX | Improve report visibility near output file | Todo | User should know what changed. |
| Docs | Keep README short and docs separated by role | Done | Do not re-merge documents. |
| Viewer | Native viewer: attribute/Pset live editing (session + explicit Save) | Todo | Reuse `IfcProcessor.modify()`/`add()` and Excel-import mutation patterns; see `DECISIONS.md` #14. |
| Viewer | Native viewer: structural editing (reassign storey, assembly grouping/regrouping) | Todo | Reuse `reassign_storeys()`/`create_assemblies()` mechanics from `process_ifc.py`. |
| Viewer | Native viewer: incremental `IfcStructureIndex` updates after edits | Todo | Avoid full snapshot rebuild per edit on large models. |
| Docs | Shared edit-policy module (protected fields, clear semantics) reused by Excel import and native-viewer editing | Todo | Do not diverge into two rule sets; see `EXCEL_CONTRACT.md`. |

## P2 - Later

Phase-2 architecture logic, dependency order, reuse map, and open decisions for the federation/
validation/collaboration features below live in [`docs/POST_MVP_PHASE2_ROADMAP.md`](./POST_MVP_PHASE2_ROADMAP.md)
(`DECISIONS.md` #27). These stay "Later" - none moves to a committed release without a deliberate
`MVP_SCOPE.md` edit.

| Area | Task | Status | Notes |
|---|---|---|---|
| Viewer | Coloring by parameter with legend | Later | Needs stable selection/properties first. |
| QA | Duplicate/overlap analysis (same-place elements) | Later - planned | Phase A1. Reuses the native viewer's per-entity AABBs; single-model, read-only; highest value-to-risk first step. See Phase-2 roadmap. |
| Validation | IDS (Information Delivery Specification) conformance | Later - planned | Phase A2. Read-only; maps IDS facets onto existing index readers (incl. Iteration-6 classifications). Engine choice = Decision D1. See Phase-2 roadmap + `DECISIONS.md` #14/#27. |
| Workflow | BCF issue workflow (import + export with viewpoints) | Later - planned | Phase A3. Reuses camera state + selection/visibility + GlobalId mapping. Findings from A1/A2 become BCF topics. Engine choice = Decision D1. See Phase-2 roadmap + `DECISIONS.md` #14/#27. |
| Viewer | Multi-IFC session (load several models at once) | Later - planned | Phase B1. Core change: identity becomes (model_id, entity_id) everywhere. Infrastructure for federation/merge/cross-model duplicate. See Phase-2 roadmap + `DECISIONS.md` #14/#27. |
| Processing | Merge several IFC into one IFC | Later - planned | Phase C1, authoring, highest risk. Engine choice (manual STEP vs ifcpatch) = Decision D2, needs its own DECISIONS entry if ifcopenshell-based. See Phase-2 roadmap. |
| Viewer | Model comparison / cross-model clash | Later - planned | Phase B2, depends on multi-IFC (B1). |
| Viewer | Legacy embedded (That Open/Fragments) viewer retirement | Later | Only after native viewer reaches parity + editing is proven stable. |
| Viewer | Cross-process native-viewer window embedding into main app window | Later | Deferred spike; process isolation is a deliberate crash-safety property, in tension with easy embedding. See `DECISIONS.md` #14. |
| Platform | Cloud/SaaS workflow | Later | Not part of desktop MVP. |
| Processing | Batch folder processing | Later | Explicitly out of first release. |

## Rules for adding tasks

- Every task must have an area, status, and priority.
- Roadmap ideas must go to P2/Later unless explicitly promoted.
- A task that touches Excel must reference `EXCEL_CONTRACT.md`.
- A task that touches viewer selection must reference `DECISIONS.md`.
- A task that changes validation rules must reference `IFC_RULES.md`.
