# REVIT-IFC Processor — Project Roadmap

**The single project-wide roadmap.** One map of the whole arc, from the shipped cleanup pipeline to
the planned federation/validation/collaboration work. It is intentionally high-level and links to the
role-specific documents for detail rather than duplicating them (the project keeps docs separated by
role — do not re-merge them).

Detail lives in:
- Frozen product contract: [`MVP_SCOPE.md`](./MVP_SCOPE.md)
- Current sprint priorities / task statuses: [`TASKS.md`](./TASKS.md)
- Native viewer hardening + editing (Step 3): [`audit/VIEWER_7_10_ROADMAP.md`](./audit/VIEWER_7_10_ROADMAP.md)
- Phase 2 architecture & logic: [`POST_MVP_PHASE2_ROADMAP.md`](./POST_MVP_PHASE2_ROADMAP.md)
- Technical decision log: [`DECISIONS.md`](./DECISIONS.md)
- Release-readiness reports: [`../reports/EXTERNAL_PILOT_READINESS_REPORT_2026-07-18.md`](../reports/EXTERNAL_PILOT_READINESS_REPORT_2026-07-18.md), [`../reports/PERFORMANCE_BENCHMARK_REPORT_2026-07-18.md`](../reports/PERFORMANCE_BENCHMARK_REPORT_2026-07-18.md), [`../reports/RELEASE_CHECKLIST_2026-07-18.md`](../reports/RELEASE_CHECKLIST_2026-07-18.md)

Positioning is fixed: **an IFC cleanup-before-coordination tool** (Revit IFC → cleanup → validation →
Trimble-Connect-ready IFC). Not a generic BIM platform. Roadmap items do not enter MVP scope without a
deliberate `MVP_SCOPE.md` edit.

---

## The arc at a glance

| Phase | Theme | Status |
|---|---|---|
| **0** | Cleanup pipeline + Excel round-trip + native viewer foundation | ✅ Done |
| **1** | External-pilot readiness (safety, performance, packaging) | ✅ Done — **conditional GO** |
| **1.x** | Close pilot coordination blockers (not engineering) | ⏳ Needs the user (real IFC2x3, clean machine, Trimble account, manual UI/visual pass) |
| **2-Edit** | Native viewer live editing (Step 3) | 🔜 Next committed engineering milestone |
| **2-A** | QA & collaboration: duplicate analysis · IDS · BCF | 📋 Planned (may run parallel to editing) |
| **2-B** | Multi-IFC federation infrastructure | 📋 Planned (after editing) |
| **2-C** | Merge N IFC → 1 IFC (authoring) | 📋 Planned (last, highest risk) |
| **Later** | Coloring-by-parameter, legacy-viewer retirement, cloud, batch | ⏸ Deferred |

---

## Phase 0 — Foundation ✅ Done

- 14-step cleanup pipeline (manual STEP parsing), proven by a golden test (all steps + controlled
  failure) and two real IFC4 production files.
- Excel export / edit / validate / import by STEP ID, typed-value preservation, workbook-conflict
  rejection, atomic write (`EXCEL_CONTRACT.md`).
- Native IfcOpenShell viewer: streaming full-model geometry, selection/visibility parity, structure
  tree — the foundation the rest of the viewer work builds on (`DECISIONS.md` #14/#17/#18).

## Phase 1 — External-pilot readiness ✅ Done (conditional GO)

Seven iterations (2026-07-17..18). Full record: the three reports linked above; decisions
`DECISIONS.md` #20-#26.

- **Safety & packaging:** destructive Trimble cleanup is opt-in with a report; portable build has a
  privacy gate (no client data), versioned EXE; demo IFC + Quick Start + Known Limitations + Release
  Notes + feedback form.
- **Performance (both real models, measured):** cold first-geometry −38%, click→highlight
  2539 ms→7.8 ms, 59–60 FPS, warm merge −17%, persistent fingerprinted + LRU caches.
- **Graphics:** real IFC material colors, flat shading, Trimble-like lighting, correct Zoom-In,
  Element/Assembly toggle, assembly tree expands to real members.
- **Data completeness:** real IFC classifications (MVP capability #10).
- **Gate:** 121 automated tests pass, ruff clean.

### Phase 1.x — remaining pilot blockers (coordination, not engineering)

These the build cannot close itself — they need the user:
1. Real **IFC2x3** file through the full workflow (all validation files are IFC4) — or accept an
   explicit IFC4-only first pilot wave.
2. **Excel round-trip on a real model through the UI** (only synthetic covered so far) — the one
   remaining substantive test gap (`MVP_SCOPE.md` release criterion #4).
3. Build test on a **clean Windows machine** (release criterion #5).
4. **Trimble Connect** upload check + a human **visual/UI acceptance** pass (colors/lighting, standard
   buttons/tooltips).

## Phase 2-Edit — Native viewer live editing (Step 3) 🔜 Next

The next committed engineering milestone; unblocks Phase 2-B/2-C per `DECISIONS.md` #14.

- Attribute/Pset editing as a session-of-edits + explicit Save (not per-edit rewrite).
- Reuse `IfcProcessor.modify()/add()/delete()/write()` and Excel-import mutation patterns — no second
  mutation mechanism.
- Shared protected-field/clear-semantics policy so editing and Excel import cannot drift
  (`EXCEL_CONTRACT.md`).
- Incremental `IfcStructureIndex` update after edits (no full snapshot rebuild per edit).
- Detail: `audit/VIEWER_7_10_ROADMAP.md` Sprint 5; P1 rows in `TASKS.md`.

## Phase 2 — Federation, validation & collaboration 📋 Planned

Full architecture, dependency logic, reuse map, acceptance and risks:
[`POST_MVP_PHASE2_ROADMAP.md`](./POST_MVP_PHASE2_ROADMAP.md). Engine decisions **locked**
(`DECISIONS.md` #27/#28).

**2-A — QA & collaboration (single-model, read-only/collaboration, low risk).** May run in parallel
with Phase 2-Edit — no technical dependency on editing.
- **A1 Duplicate/overlap analysis** — reuses the native viewer's per-entity AABBs; single-model;
  **recommended first concrete step** (best value-to-risk). Open item D3: precise duplicate
  definition + tolerances, to be set when scheduled.
- **A2 IDS conformance** — maps IDS facets onto existing index readers (incl. classifications).
  Engine: **`ifctester`** behind an adapter (D1 accepted).
- **A3 BCF** — import/export with viewpoints; reuses camera + selection/visibility + GlobalId
  mapping; findings from A1/A2 become BCF topics. Engine: **BCF library** behind an adapter (D1
  accepted). New bundled deps — confirm portable-size/licensing when scheduling.

**2-B — Multi-IFC federation infrastructure (after editing).**
- B1 Multi-IFC load — identity becomes **(model_id, entity_id)** everywhere (a mechanical refactor to
  do before cross-model features).
- B2 Cross-model duplicate/clash — extends A1's engine across models.
- B3 Federated view — shared world CRS / georeferencing (the hard part; prerequisite for meaningful
  B2 and C1).

**2-C — Merge N IFC → 1 IFC (authoring, highest risk, last).**
- Engine: **ifcopenshell/`ifcpatch`** in the isolated process (D2 accepted) — the first authoring use
  of ifcopenshell, bound by the data-safety guardrails in `DECISIONS.md` #28 (no source overwrite;
  GlobalId collisions / unit / spatial reconciliation reported not auto-resolved; full provenance
  report; deterministic; gated behind Phase 2-B). Does **not** relax the manual-STEP rule for the
  cleanup pipeline.

## Later ⏸

Coloring-by-parameter with legend; legacy embedded (That Open/Fragments) viewer retirement (only
after native editing is proven stable); cross-process window embedding; cloud/SaaS; batch folder
processing. See `TASKS.md` P2.

---

## Invariants that bind every phase

- **Data safety:** output never overwrites a source; no silent loss; every mutating operation reports
  what changed.
- **Manual STEP vs ifcopenshell:** the cleanup pipeline stays manual STEP; ifcopenshell is scoped to
  the native viewer (geometry), read-only analysis (IDS/BCF), and merge authoring only (`DECISIONS.md`
  #14/#28).
- **Process isolation:** IfcOpenShell/OpenCASCADE work runs in the isolated viewer/analysis process.
- **Scope discipline:** roadmap ≠ MVP; promotion requires a deliberate `MVP_SCOPE.md` edit.

## Current readiness snapshot (2026-07-18)

- MVP capabilities: ~18/20 objectively verified; 2 (Excel round-trip on a real file via UI) covered
  only on synthetic fixtures.
- Release criteria: 3, 6 met; 1 nearly; 4, 5 open (coordination items above).
- Native viewer: ~8/10 (nav/selection/inspection complete & fast; editing not started).
- Overall: ~85–90%, **conditional GO** — remaining work is coordination/environment, not open
  engineering. Full rationale: `../reports/EXTERNAL_PILOT_READINESS_REPORT_2026-07-18.md`.
