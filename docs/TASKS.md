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
| Build | Keep portable build reproducible | In progress | `build_portable.ps1 -Clean`; VERIFY on a clean target machine. |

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

## P2 - Later

| Area | Task | Status | Notes |
|---|---|---|---|
| Viewer | Coloring by parameter with legend | Later | Needs stable selection/properties first. |
| Viewer | Multi-IFC session | Later | Do not mix with MVP. |
| Viewer | Model comparison | Later | Depends on multi-IFC. |
| Viewer | Structure-first loading for large models | Later | Only if performance requires it. |
| Workflow | BCF issue workflow | Later | Separate layer over stable viewer. |
| Platform | Cloud/SaaS workflow | Later | Not part of desktop MVP. |
| Processing | Batch folder processing | Later | Explicitly out of first release. |

## Rules for adding tasks

- Every task must have an area, status, and priority.
- Roadmap ideas must go to P2/Later unless explicitly promoted.
- A task that touches Excel must reference `EXCEL_CONTRACT.md`.
- A task that touches viewer selection must reference `DECISIONS.md`.
- A task that changes validation rules must reference `IFC_RULES.md`.
