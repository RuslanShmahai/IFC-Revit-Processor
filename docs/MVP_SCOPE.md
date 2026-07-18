# MVP Scope (Frozen)

**Status: FROZEN.** This document is the single authoritative definition of what "MVP" means for IFC Manager. It replaces informal or partial MVP descriptions that may exist elsewhere. Current implementation status against this scope is tracked separately in `reports/IFC_Manager_MVP_Status.xlsx` and summarized in `reports/IFC_Manager_MVP_Status_Summary.md` - this document does not change when the implementation changes; only the status reports do.

Product positioning, target market, and long-term roadmap live in `docs/PRD_IFC_Manager.md`. This document narrows that broader product vision down to one frozen, releasable MVP.

## Product purpose

IFC Manager MVP is a Windows desktop application that lets a BIM specialist clean up and check a Revit-exported IFC file, review and correct its data safely through Excel, visually confirm the result in a 3D viewer, and produce a new, coordination-ready IFC file - without ever risking or losing the original file.

## Target user

Primary: a BIM coordinator or BIM specialist who receives IFC files exported from Revit and needs to prepare them for a coordination platform (such as Trimble Connect) before other teams use them.

Secondary (not the MVP's primary design target, but they use the same tool): a BIM manager who defines cleanup rules, and a model reviewer checking a deliverable before it goes out.

## Main user problem

Revit's IFC export is frequently messy: elements land on the wrong storey, spatial names are inconsistent, property sets are cluttered with noise, and some values are missing or wrong. Today, fixing this requires manual editing that is slow, error-prone, and hard to double-check. The user needs one tool that cleans the file, lets them safely review and correct data in a format they already know (Excel), and lets them see the result before sending it onward - all without ever damaging the original export.

## MVP workflow

```text
Open one IFC file
  -> Run supported cleanup and normalization operations
  -> Save the result as a new IFC file (original file untouched)
  -> Review the result in the native 3D viewer (navigate, select, hide/show, inspect data)
  -> Export supported data to Excel, edit it, and validate the workbook
  -> Import the validated Excel changes into a new IFC file
  -> Review processing results, warnings, and errors at every step
```

## Included capabilities

The MVP includes exactly the following 20 capabilities. Each is tracked individually in the status report.

1. Open one IFC file.
2. Run supported IFC cleanup and normalization operations.
3. Save the result as a new IFC file without modifying the original file.
4. Review the model in an integrated native 3D viewer.
5. Navigate the model using orbit, pan, zoom, and reset-view controls.
6. Select IFC elements in the 3D model.
7. Highlight selected elements.
8. Hide and show elements.
9. Review the IFC spatial structure using the model tree.
10. Review element information, including: IFC entity type; GlobalId; name; attributes; property sets; properties; classifications where available.
11. Run the currently supported IFC validation and cleanup rules.
12. Review processing results, warnings, and errors.
13. Export supported IFC data to Excel.
14. Edit supported values in Excel.
15. Validate the workbook before applying changes.
16. Import supported Excel changes back into a new IFC file.
17. Preserve supported IFC data types during Excel import.
18. Prevent accidental import of an Excel workbook created from an unrelated or incompatible IFC model.
19. Save the resulting IFC safely so an interrupted operation does not leave a corrupted final file.
20. Provide understandable feedback about: completed operations; applied changes; skipped changes; warnings; validation problems; failed operations; output-file location.

## Excluded capabilities

The following are explicitly **not** part of the MVP:

- Universal internal table of all IFC elements.
- Advanced in-application data grid.
- Advanced table filtering and grouping.
- Direct property editing inside the viewer.
- Geometry editing.
- Multiple IFC models open simultaneously.
- Model federation.
- Version comparison.
- BCF (BIM Collaboration Format) issue workflow.
- IDS (Information Delivery Specification) validation.
- Cloud collaboration.
- Multi-user collaboration.
- AI features.
- Plugin architecture.
- Universal IFC authoring.
- Full BIM-authoring functionality.
- Complex undo and redo.
- Full audit history.
- Support for every rare IFC entity and workflow.

**Features excluded from MVP may be considered after user testing.** MVP scope must not expand automatically. Any future feature is added only after a product decision, user evidence, or a confirmed technical requirement - see the Change-control rule below.

## MVP completion definition

The MVP is complete when all 20 included capabilities above are either:

- **VERIFIED COMPLETE** - implemented, and there is direct evidence (a passing test, a documented real-file check, or a reproducible manual workflow) that the capability works as intended;

or

- **formally accepted with a documented limitation** that does not compromise IFC data safety or the main user workflow (open workflow -> clean -> save -> review -> Excel round-trip -> save).

A capability that is merely "code exists for this" is not sufficient for either outcome above.

## Release criteria

IFC Manager MVP may be released only when:

1. Every included capability is VERIFIED COMPLETE or formally accepted per the completion definition above.
2. No open P0 (release-blocking) item remains in `reports/IFC_Manager_MVP_Status.xlsx` - "MVP Blockers" sheet.
3. The automated test suite passes.
4. The Excel round-trip (export, no-op re-import, and edited-value re-import) has been verified against a real IFC file, not only synthetic test fixtures.
5. The application has been built and started on a Windows machine outside the development environment.
6. Known limitations are written down, not silently accepted.

## Change-control rule

**The MVP scope is defined in `docs/MVP_SCOPE.md`.**

New features must not be added to MVP without an explicit product decision. If a new idea, request, or finding comes up during development:

1. It is recorded (in `docs/PRD_IFC_Manager.md`'s roadmap or `docs/audit/` as appropriate).
2. It is evaluated against real user evidence or a confirmed technical/safety requirement.
3. Only after an explicit decision to include it does this document get updated - and that update is itself a deliberate edit to this frozen file, not an incidental one.

Anyone (human or AI agent) working on this project should treat the 20 capabilities above as the complete MVP contract until this document is explicitly revised.
