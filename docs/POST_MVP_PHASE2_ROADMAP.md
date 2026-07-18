# Post-MVP Phase 2 Roadmap — Federation, Validation & Collaboration

**Status: PLANNING (product-directed 2026-07-18). Not scheduled work, not started.**

This document plans the five capabilities the product owner asked to plan next:

1. **BCF** support (issue/topic import + export with viewpoints).
2. **IDS** conformance checking (Information Delivery Specification validation).
3. **Duplicate/overlap analysis** — elements occupying the same place (double-export / clash-of-self).
4. **Multi-IFC loading** — several models open at once.
5. **Merge** several IFC into one IFC.

All five are **explicitly excluded from the frozen MVP** (`docs/MVP_SCOPE.md`) and were parked as
"Later" in `docs/TASKS.md` P2. `docs/DECISIONS.md` #14 sequenced them strictly after the native
viewer proves navigation/selection/**editing** parity. Navigation/selection/inspection parity is
now proven (Iterations 1-7, `reports/EXTERNAL_PILOT_READINESS_REPORT_2026-07-18.md`); live editing
(Step 3) is not started. **This document does not change MVP scope or start implementation** — it
records the architecture logic, dependency order, reuse map, and the decisions that must be made
before any of it is scheduled. See `DECISIONS.md` #27 for the planning decision and the two open
forks.

---

## 1. Guardrails carried in from the existing project

These are not negotiable within this plan; they constrain every option below.

- **Data safety.** Output IFC never overwrites any source. No silent data loss. Every operation
  that adds/removes/reconciles data produces a report (counts, what came from where), like the
  existing 14-step pipeline and the destructive-step report (`processing_report.py`, `DECISIONS.md` #20).
- **Manual STEP vs. ifcopenshell boundary.** The core cleanup pipeline (`process_ifc.py`) stays
  manual STEP parsing. `ifcopenshell` is currently scoped to the native viewer's geometry path only
  (`DECISIONS.md` #14). Three of the five features (IDS, BCF, merge) live in the ifcopenshell
  *ecosystem* (`ifctester`, `bcf-client`/`ifcopenshell.bcf`, `ifcpatch`) — **none of those packages
  are installed today** (confirmed 2026-07-18). Adopting them is a scope + dependency + portable-size
  decision, not a given (see §6, Decision D1/D2).
- **Process isolation.** The native viewer runs as a separate process for crash safety
  (`DECISIONS.md` #14). Any analysis/authoring that leans on IfcOpenShell/OpenCASCADE should run in
  that isolated process, not the main UI process.
- **Roadmap discipline.** Nothing here enters MVP scope without a deliberate `MVP_SCOPE.md` edit.

---

## 2. What already exists that Phase 2 builds on (reuse map)

| Existing asset | Where | Phase-2 consumer |
|---|---|---|
| Per-entity world-space AABBs (`entityBounds`, aligned with `entityRanges`) | `assets/viewer/native_viewer_template.html`, built during chunk merge | **Duplicate/overlap** broad-phase acceleration structure — already computed, no new pass |
| `IfcStructureIndex` readers: type, attributes, Psets, **classifications** (Iteration 6) | `ifc_structure_index.py` | **IDS** facet evaluation (Entity/Attribute/Property/Classification) |
| Material association parsing (`IFCRELASSOCIATESMATERIAL`) | `process_ifc.py` (destructive step) — read-only reader needs extracting | **IDS** Material facet |
| Camera state (`camera.position`, `controls.target`, fov) + selection/visibility JS + `GlobalId`↔entity mapping (snapshot `globalId`) + `QWebChannel` bridge | native viewer | **BCF** viewpoint capture/restore |
| Selection overlay (flat `#00d5ff`), Hide/Isolate/Show All | native viewer | Highlighting findings (duplicates, IDS failures, BCF components) |
| Report writers (`.report.json/.md`, "Destructive Changes" section) | `processing_report.py` | All findings reports |
| Persistent geometry cache keyed per source path + LRU + fingerprint (Iteration 4) | `native_viewer_app.py` | **Multi-IFC** — already per-source; needs concurrent serving + model-id keying |
| STEP rewrite primitives (`IfcProcessor.modify/add/delete/write`, ref-rewrite) | `process_ifc.py` | **Merge** authoring (one option) |

---

## 3. Dependency logic and phasing

Two facts drive the order:

- **Duplicate detection, IDS, and BCF are single-model, read-only (or collaboration-only) and depend
  only on navigation/selection parity — which is done.** They do NOT technically need multi-IFC or
  editing. (Revit's #1 real defect is double-exported elements *within one file* — single-model
  duplicate detection is high-value on its own.)
- **Multi-IFC is infrastructure; Merge is authoring and the highest-risk data operation.** Merge
  benefits from multi-IFC being solid first.

```
                 [native viewer: nav/selection parity — DONE]
                                   │
        ┌──────────────────────────┼───────────────────────────┐
        ▼                          ▼                            ▼
  PHASE A (read-only QA + collaboration, single-model, low risk)
     A1 Duplicate/overlap detection ──┐
     A2 IDS conformance checking ──────┼──►  findings  ──►  A3 BCF import/export
        (reuses AABBs + index)         ┘                       (viewpoints)
                                   │
                                   ▼
  PHASE B (multi-model infrastructure)
     B1 Multi-IFC load (model-id dimension across viewer/index/cache/selection)
     B2 Cross-model duplicate/clash (extends A1)
     B3 Federated view (shared world coords / georeferencing)
                                   │
                                   ▼
  PHASE C (authoring, highest risk)
     C1 Merge N IFC → 1 IFC (id renumber + spatial reconcile + unit/placement + GlobalId policy)
```

**Sequencing recommendation (amends the blanket "after editing" in `DECISIONS.md` #14):** allow
**Phase A to proceed in parallel with the native-viewer editing work (Step 3)** — it has no technical
dependency on editing and delivers standalone QA value on the current viewer. Keep **Phase B and C
after editing** as #14 intended (heavier; C is authoring). This re-sequencing is a product decision
recorded as `DECISIONS.md` #27 — it is a proposal, not a unilateral override of #14.

---

## 4. Phase A — QA & collaboration on the single-model viewer

### A1. Duplicate / overlap analysis

**Goal:** find elements occupying the same place (double-export duplicates first; soft spatial
overlap as a lower-severity class).

**Logic:**
- **Broad phase:** uniform spatial grid / BVH over the existing per-entity world-space AABBs. Pairs
  sharing a cell with overlapping AABBs → candidates. (Acceleration structure already exists.)
- **Classification of a candidate pair:**
  - *Duplicate GlobalId* — same `GlobalId` on two entities (schema-illegal, strongest signal;
    geometry not even needed).
  - *Geometric duplicate* — same IFC type + centroid within tolerance + AABB extents within
    tolerance + a cheap geometry signature (triangle count / bbox volume) within tolerance ⇒
    "likely the same element exported twice."
  - *Overlap / interference* — AABBs overlap beyond tolerance but not a duplicate ⇒ soft self-clash
    (kept as a distinct, lower-severity finding; NOT full clash detection, which stays out of scope).
- **Tolerances configurable** (centroid mm, volume %, extent %) with sane defaults.

**Output:** findings list (pair, type, reason, confidence) → `.report.json/.md` (reuse report infra)
+ viewer highlight (reuse selection overlay) + optional BCF export (A3).

**Risk:** low (read-only). Broad-phase must stay near-linear on 55k+ entities — grid bucketing, not
O(n²) pairwise. Runs in the isolated viewer process.

**Acceptance:** on the real KR structural model, known double-exports are found; a hand-planted
duplicate is detected; a clean model yields zero false duplicates at default tolerances.

### A2. IDS conformance checking

**Goal:** validate a model against a buildingSMART IDS (XML) spec set; report pass/fail per
requirement per element; read-only.

**Logic:** parse IDS → each *specification* = applicability facets + requirement facets. Select
applicable entities, evaluate requirement facets. Facet → existing reader mapping:

| IDS facet | Evaluated via |
|---|---|
| Entity / PredefinedType | `node_kind` + attribute readers |
| Attribute | `_first_string` / decoded attribute positions |
| Property (Pset.Prop = value / pattern / range) | `selected_properties` / `_collect_psets` |
| Classification (system / code) | `classification_associations` (Iteration 6) |
| Material | new read-only material reader (extract from the destructive-step parsing) |
| PartOf | spatial/aggregation relations already in the index |

**Output:** per-spec pass/fail + per-entity failing facets → report → failures exportable as BCF
issues (A3).

**Risk:** low (read-only). Correctness risk is in faithful IDS semantics (cardinality, restrictions,
patterns) — mitigated by the library choice in Decision D1.

**Acceptance:** a known IDS + a known model produce the same pass/fail as buildingSMART's reference
`ifctester`, on both a passing and a deliberately failing element.

### A3. BCF import / export

**Goal:** load/save `.bcfzip`; each Topic carries viewpoints (camera + component selection/visibility
+ snapshot) and comments/status.

**Logic:**
- **Export:** from a finding (A1/A2) or a manual selection → new Topic. Capture camera (add a
  `getViewpoint` bridge call — camera state already exists), selected + hidden `GlobalId`s, and a
  rendered PNG. Write standards-compliant `.bcfzip`.
- **Import:** read `.bcfzip` → list Topics → on click, restore viewpoint: set camera (add a
  `setViewpoint` bridge), select components by `GlobalId` (map via the index), apply visibility.

**Output:** round-trippable BCF that other tools (Trimble Connect, Solibri, BIMcollab) can open.

**Risk:** low-medium. BCF schema fidelity (v2.1 vs v3, coordinate conventions Y-up vs the model's
Z-up) — the viewer already handles the Z-up↔Y-up rotation, so BCF camera math must reuse the same
transform, not reinvent it.

**Acceptance:** a BCF exported here opens in Trimble Connect with the correct camera + highlighted
element; a BCF authored elsewhere restores its viewpoint here.

---

## 5. Phase B — Multi-model infrastructure

### B1. Multi-IFC load

**Core change:** identity becomes the tuple **(model_id, entity_id)** everywhere — STEP `#123` in
file A ≠ `#123` in file B, so a bare entity_id is ambiguous the moment two models are open.

- **Viewer:** one geometry group per model; `entityRanges`/`entityBounds`/selection keyed by
  (model_id, entity_id); raycaster returns the tuple.
- **Structure tree:** a top-level model node per loaded file; each model's spatial tree beneath it.
- **Cache:** already keyed per source path (good) — needs concurrent serving + model-id namespacing
  in the served chunk URLs.
- **Details/selection/visibility/BCF/duplicate:** all gain the model dimension.

**Risk:** medium — touches every place that currently assumes a single entity_id space. Do it as a
mechanical (model_id, entity_id) refactor *before* adding cross-model features, or the ambiguity
leaks everywhere.

### B2. Cross-model duplicate / clash

Extends A1's engine to candidate pairs drawn from *different* models (the federation-time overlap
case) — same broad/narrow phases, now across the shared world coordinate space.

### B3. Federated view / georeferencing

Models must sit in one shared world CRS to align: reconcile via `IfcSite` RefLatLong /
`IfcMapConversion` / local placement. Without this, federated models float apart. This is the hard
part of B and a prerequisite for meaningful B2 and C1.

---

## 6. Phase C — Merge N IFC → 1 IFC (authoring)

**Goal:** produce one new coordination-ready IFC from several, original files untouched.

**Logic (regardless of engine):**
1. Pick/synthesize a single `IfcProject` root. Reconcile Sites/Buildings/Storeys (match by
   name+elevation, or keep separate under one project — a reported policy, not silent).
2. **Renumber** all STEP entity ids of models 2..N to avoid collision with model 1; rewrite every
   ref. (Wholesale version of the ref-rewrite `process_ifc.py` already does.)
3. **GlobalId collisions:** detect; policy = report + keep both (different elements) or fail — never
   silently drop. Reported.
4. **Units + placement:** reconcile units; apply each model's world transform so geometry lands
   correctly (depends on B3).
5. Write one output; never overwrite any source (existing invariant). Full report: provenance per
   element, id-remap summary, GlobalId collisions, unit conversions.

**Risk: highest of all five** — it reconstructs the spatial graph and reconciles units/placement,
which the manual STEP pipeline has no machinery for. This is why it is last.

---

## 7. Cross-cutting decisions — DECIDED (2026-07-18, `DECISIONS.md` #28)

**D1 — IDS/BCF engine — ACCEPTED.** Adopt buildingSMART `ifctester` (IDS) + a BCF library
(`bcf-client`/`ifcopenshell.bcf`) behind a thin adapter in the isolated process. Read-only (IDS) /
collaboration-only (BCF), no cleanup-output mutation. New bundled deps (not installed today) —
confirm portable-size + licensing when Phase A is scheduled.

**D2 — Merge engine — ACCEPTED with guardrails.** ifcopenshell-based merge (`ifcpatch` MergeProject
or equivalent) in the isolated process. First authoring use of ifcopenshell; does NOT relax #14 —
the core cleanup pipeline stays manual STEP, merge is a separate authoring operation. Guardrails
(no source overwrite; GlobalId collisions/unit conversions/spatial reconciliation reported not
auto-resolved; full provenance report; deterministic; isolated process; gated behind Phase B and
editing) are binding — see `DECISIONS.md` #28.

**D3 — Duplicate definition & tolerances — PROPOSED (confirm as task 1 of Sprint A1.1 below).** Three
finding classes with distinct severity, so a wall + its cladding overlapping is not mislabeled a
"duplicate":
- **Duplicate GlobalId** (severity: error) — two entities share an identical GlobalId. Schema-illegal;
  no geometry needed.
- **Geometric duplicate** (severity: warning) — same IFC type + centroid within tolerance + AABB
  extents within tolerance + matching triangle-count signature ⇒ "same element exported twice".
- **Spatial overlap** (severity: info) — AABBs overlap beyond a threshold but the pair is not a
  duplicate. A distinct, lower-severity class; NOT full clash detection.

Proposed default tolerances (configurable): centroid ≤ 10 mm; AABB-extent match ≤ 5 %; triangle-count
exact. Confirm before locking (this is what the user actually sees as "duplicates").

**D4 — MVP scope.** Unchanged: promoting any Phase-2 feature to a committed release is a deliberate
`MVP_SCOPE.md` edit (change-control rule), not incidental.

---

## 8. Next sprint — A1.1: duplicate-detection engine (headless)

Phase A1 is the first concrete step (highest value-to-risk, read-only, no heavy new dependency, and
it produces the shared "findings" object that A2/A3 consume). A1 is split into two one-pass sprints so
the correctness-critical engine is proven headless before any UI risk:

- **Sprint A1.1 (next):** detection engine + findings object + report. Fully headless and testable.
- **Sprint A1.2 (after):** native-viewer integration — "Analyze duplicates" action, findings-list
  panel, click-to-highlight a pair (reuse the selection overlay), navigate.

### Sprint A1.1 tasks (each ends in code + tests; docs/graph update at the end)

1. **Confirm D3** (definition + default tolerances above) and codify it as a small config dataclass
   (`DuplicatePolicy`: the three classes + tolerances).
2. **Per-entity geometry summary.** Compute AABB + centroid + triangle-count per entity **in Python
   during the existing `native_geometry_stream` extraction pass** (the vertex data is already in
   memory there — no second geometry read). Persist the summary table alongside the geometry chunk
   cache (same fingerprint/LRU keying as Iteration 4), so warm re-analysis is instant.
3. **Detection engine** (`duplicate_analysis.py`, pure Python, isolated process): broad-phase uniform
   spatial grid over centroids/AABBs → candidate pairs (near-linear, never O(n²)); classify each pair
   (GlobalId dup / geometric dup / overlap) using the summary + `IfcStructureIndex` (type, GlobalId).
4. **Findings object + report.** A serializable `Finding` (pair, class, severity, reason, confidence)
   and a `.report.json/.md` writer reusing `processing_report.py` conventions. **This is the shared
   contract A2 (IDS failures) and A3 (BCF topics) will reuse — freeze its shape deliberately.**
5. **Tests (golden + smoke):** synthetic model with a planted duplicate GlobalId; a planted geometric
   duplicate; a clean model (zero false positives at default tolerances); a broad-phase near-linear
   scaling check; a real-model smoke on the KR structural file.

**Acceptance:** on the real KR model, known double-exports are found and a hand-planted duplicate is
detected; a clean model yields zero duplicates at defaults; the report round-trips; the whole run is
read-only and touches no source file.

**Out of scope for A1.1:** any viewer UI (→ A1.2), any multi-model/cross-model logic (→ Phase B), any
mutation/merge (→ Phase C).
