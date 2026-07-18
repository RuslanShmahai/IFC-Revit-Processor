# IFC Manager - MVP Status Summary

Written for the product owner. Full detail lives in `reports/IFC_Manager_MVP_Status.xlsx`; the frozen scope this is measured against lives in `docs/MVP_SCOPE.md`.

Every claim below was checked against the actual application code, tests, and existing QA records on 2026-07-12 - nothing here is copied from an earlier plan without re-checking it.

## Current MVP readiness

**70-80%**

How this was calculated: of the 52 tracked MVP-related items, 34 are fully verified COMPLETE, 7 are PARTIALLY COMPLETE, 1 is implemented but not yet verified, 9 have not been started, and 1 is blocked pending other work. Averaging every item's individual completion estimate gives about 73%; restricting to only the items required for the frozen MVP scope gives about 77% - hence the 70-80% range. This is a rough, evidence-based estimate, not a precise measurement, and it should not be read as more exact than that.

One more number matters more than the overall average: of the items marked release-blocking (P0), 94% of the *work* is already done - but the 3 P0 items that are **not** done are serious enough on their own to block release (see "MVP blockers" below).

## What already works

- Opening an IFC file, running the 14-step cleanup pipeline, and saving a new output file - proven by an automated test that exercises all 14 steps, and by a real 177 MB production IFC4 file processed with zero errors.
- The native 3D viewer: full-model loading, orbit/pan/zoom, reset-to-fit view, click-to-select, highlight, hide/show, and a structure tree with checkboxes - all confirmed through real manual testing on a real ~388 MB model, including two rounds where crashes were found and fixed.
- Seeing an element's IFC type, GlobalId, name, and basic attributes.
- Excel export, edit, and import - including the data-safety features that were the biggest concern in the earlier technical audit: edited Yes/No and numeric values now keep their correct type instead of turning into plain text, a workbook exported from a different file is detected and rejected, duplicate rows/columns are rejected, and the final file is written safely so a failure can't leave a half-written result.
- The original IFC file and GlobalIds are never altered by any workflow.
- A working Windows portable build.
- 63 automated tests that catch regressions automatically before they reach a user.

## What is partially complete

- **Seeing property values** works for most values, but a few less-common value types (e.g. certain boolean or number formats) may still display in a raw, less readable form.
- **Validation and error messages** tell the user something is wrong, but don't always point at exactly which element caused it.
- **IFC4 support** - the cleanup step is proven on a real file, but the viewer and Excel steps on that same real file have not been formally confirmed yet (the checklist for this exists and is simply not finished).
- **Large-model testing** - the viewer and the cleanup pipeline have each separately been shown to handle a large real file, but never in one single, documented pass covering both together.

## What is not complete

- **Classification display** (e.g. Uniclass/Omniclass codes) - not implemented at all, even though it is part of the frozen MVP definition.
- **IFC2x3 testing on a real file** - only small synthetic test files have been used for IFC2x3; the two real production files available are both IFC4.
- A dedicated **demo file**, a **quick-start guide**, a **release version number**, and **release notes** - none exist yet.
- Testing the built application on a **clean Windows machine** without the development setup - not yet done.
- **Pilot testing with real BIM specialists** - not started, and realistically can't start yet (see below).

## MVP blockers

Three release-blocking (P0) items are not yet done:

1. **One cleanup step can silently delete real IFC data with no way to see what it removed or turn it off separately.** This is the single most important open item. It is a deliberate feature (a Trimble-Connect-specific cleanup step), not an accident, but right now a user has no visibility into exactly what it deleted, and no way to skip only this step while keeping the rest of the cleanup.
2. **The real-model checklist for IFC4 (the primary supported format) is unfinished** - specifically, the viewer and Excel steps have not been confirmed on the same large real file that the cleanup step was already proven on.
3. Directly related to the above: **large-model testing has not been done as one complete, documented pass.**

A fourth item is not release-blocking by priority, but cannot proceed until the above are resolved: **pilot testing with real users is blocked** until there is a demo file, a quick-start guide, and the P0 items above are closed.

## Next five tasks

1. Make the risky cleanup step's deletions visible in the report, and let a user skip just that step with a clear understanding of the trade-off.
2. Finish the already-written IFC4 viewer/Excel checklist on the real production file that the cleanup step was already tested on.
3. Get one real IFC2x3 file and run it through the same checklist, to close the second supported-schema gap.
4. Create a small, sanitized demo IFC file - and stop the portable build from accidentally including real client files (this was observed happening this session).
5. Write a one-page quick-start guide and assign a real version number with release notes.

## Recommended work sequence

1. Close the 3 P0 blockers above (data-safety and real-model confidence).
2. Fill the remaining MVP gaps (classifications display, IFC2x3 real-model test).
3. Prepare release materials (demo file, quick-start guide, version/release notes).
4. Test the build on a clean Windows machine and walk the full release checklist.
5. Run a pilot with real BIM specialists and gather feedback before any public release.

Full task-by-task detail with sizes and dependencies is in the "Roadmap" sheet of the Excel report.

## Features excluded from MVP

Explicitly out of scope for this release - not blockers, not overlooked, deliberately deferred: a universal internal data table, advanced filtering/grouping, direct property editing inside the viewer, geometry editing, multiple models open at once, model federation, version comparison, BCF, IDS validation, cloud/multi-user collaboration, AI features, a plugin system, full BIM-authoring capability, complex undo/redo, and full audit history. Full reasoning for each is in the "Post-MVP" sheet of the Excel report. None of these may be added to the MVP without an explicit product decision - see the Change-control rule in `docs/MVP_SCOPE.md`.

## Release decision

**INTERNAL MVP READY**

Why: the core workflow (open, clean, save, view, Excel round-trip) is real and well-tested, including the data-safety fixes that were the biggest concern in the earlier technical audit. That is enough for the product owner or internal team to use the tool and evaluate it firsthand.

It is not yet **PILOT READY** because: one confirmed data-safety gap (the unprotected destructive cleanup step) has not been closed, the real-model checklist for the primary supported format is unfinished, there is no demo file or quick-start guide to hand to an outside user, and the build has never been run on a machine outside development. Closing the 5 tasks above is what would move this from "ready for us to use" to "ready to hand to a BIM specialist outside the team."
