# Viewer Hardening Roadmap

This roadmap tracks the current effort to bring the viewer stack to 7/10+ across responsiveness, large-IFC stability, parity, and maintainability.

## Status (2026-07-18)

Sprints 1-4 below are substantially met on the **native** viewer path, confirmed by the
external-pilot pass (Iterations 1-7, see `reports/EXTERNAL_PILOT_READINESS_REPORT_2026-07-18.md`).
Measured on both real models (370 MB / 24k elements, 55k-element structural): click->highlight
<60 ms, 59-60 FPS, cold first-geometry 32-39 s, warm reload 5-17 s, persistent
fingerprinted+LRU caches, real material colors, real classifications, assembly tree expands to
members. The legacy embedded (That Open/Fragments) viewer is unchanged and remains the fallback
until native editing is proven (P2 retirement item in `docs/TASKS.md`).

Assessed readiness after this pass:

- Current Viewer Readiness: **~8/10** (navigation/selection/visibility/inspection complete and
  fast on real models; live editing not started).
- Large IFC Readiness: **~8/10** (both real models load and interact smoothly; `ifcopenshell.open()`
  ~20-27 s floor and ~6 GB cold peak RSS are the remaining hard costs, documented not fixed).
- Trimble Connect Feature Parity: **~7/10** for *review* (colors/lighting/selection/classification);
  editing, measurement, section planes, multi-model remain gaps by design (frozen MVP excludes them).
- Architecture Scalability: **~7/10** (shared selection/visibility policy reused, not re-ported;
  process isolation preserved).

## Original Target

- Current Viewer Readiness: 7/10+
- Large IFC Readiness: 7/10+
- Trimble Connect Feature Parity: 7/10+
- Architecture Scalability: 7/10+

## Sprint 1: Fast UI Paths

- Keep model-click hot path immediate: highlight, active entity, title/meta, and viewer state only.
- Keep details lazy and cached per `entity_id + tab`.
- Keep the loader overlay blocking interaction until the viewer is ready, then fade it out cleanly.
- Acceptance: clicking a large IFC feels immediate; switching detail tabs does not recompute inactive tabs.

## Sprint 2: Large IFC Stability

- Keep reverse selection two-stage: immediate selection first, deferred tree reveal second.
- Keep checked-state cache incremental and avoid full-tree scans in steady state.
- Strengthen geometry/snapshot cache reuse for repeated loads.
- Acceptance: large subtree selection and repeated reloads do not freeze the UI.

## Sprint 3: Action Parity

- Keep `Hide`, `Isolate`, `Unhide All`, `Zoom In`, `Show/Hide Details`, and selection mode behavior aligned.
- Keep native and host selection/visibility semantics visibly identical.
- Acceptance: the same user action produces the same visible result in native and host paths.

## Sprint 4: Architecture Consolidation

- Keep selection expansion, checked-state, reveal policy, and detail caching behind shared policy helpers.
- Reduce duplication between native viewer and host mixins.
- Acceptance: future viewer changes touch fewer places and do not drift between code paths.

## Sprint 5 (next): Live editing (native viewer Step 3)

The next major native-viewer milestone, gated behind proven review parity (now reached).

- Attribute/Pset editing as a session-of-edits-in-memory + explicit Save (not per-edit rewrite).
- Reuse `IfcProcessor.modify()`/`add()`/`delete()`/`write()` and the Excel-import mutation
  patterns; do NOT build a second IFC-mutation mechanism.
- Extract a shared protected-field/clear-semantics policy so editing and Excel import cannot
  drift (`docs/EXCEL_CONTRACT.md`).
- Incremental `IfcStructureIndex` update after edits (avoid full snapshot rebuild per edit).
- See `DECISIONS.md` #14/#18 and the P1 rows in `docs/TASKS.md`.

## Guardrails

- Do not change IPC, file formats, or Excel contracts in this work.
- Use tests and graphify updates with each completed pass.
- Treat Excel roundtrip, bridge, and structure-index tests as regression guardrails.
