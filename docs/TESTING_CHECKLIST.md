# Testing Checklist

## 1. Purpose

Use this checklist before release, before portable build delivery, and after changes to processing, Excel or viewer behavior.

## 2. File handling

- [ ] Source IFC can be selected.
- [ ] Output IFC path is suggested automatically.
- [ ] Source IFC and Output IFC cannot be the same path.
- [ ] `Run` is disabled when Source IFC is missing.
- [ ] Invalid Source IFC path produces a clear UI error.
- [ ] Last selected folder behavior works if implemented.

## 3. Processing pipeline

- [ ] Run with all configured processing steps enabled.
- [ ] Run with each individual step disabled at least once on a small test model.
- [ ] Disabled step does not execute.
- [ ] Processing runs without freezing UI.
- [ ] Progress reaches 100% on success.
- [ ] Current phase text updates during processing.
- [ ] Failure shows readable error.
- [ ] Traceback is written to log/report.
- [ ] Output IFC is created only after successful write.
- [ ] Processing report is created next to output.
- [ ] Manual smoke test: run normal processing and confirm `.report.txt`, `.report.json`, and `.report.md` are created.
- [ ] Manual smoke test: trigger a controlled failure if practical and confirm `.report.json` and `.report.md` still contain the error details.

## 4. Spatial structure

- [ ] Project / Site / Building names are read from source.
- [ ] Manual Project name override works.
- [ ] Manual Site name override works.
- [ ] Manual Building name override works.
- [ ] Empty override fields use automatic/default behavior.
- [ ] Storey reassignment works using `Level`.
- [ ] Storey reassignment works using `IfcSpatialContainer.Level`.
- [ ] Elements with missing level source are reported.
- [ ] Output hierarchy is readable as Project / Site / Building / Storey / Elements.

## 5. Pset visibility

- [ ] Pset scan works on selected IFC.
- [ ] Pset count is displayed.
- [ ] Parameter count is displayed.
- [ ] `All` selects available non-blocked Psets/parameters.
- [ ] `None` deselects available non-critical Psets/parameters.
- [ ] Critical Psets cannot be accidentally disabled.
- [ ] Parameter-level visibility works inside an allowed Pset.
- [ ] Non-allowed Pset relations are removed from output IFC.
- [ ] Allowed Psets remain visible in output IFC.

## 6. Excel export

- [ ] Export XLSX can be created from selected IFC.
- [ ] XLSX contains `STEP ID`.
- [ ] XLSX contains actual IFC class.
- [ ] XLSX contains expected Product group fields.
- [ ] XLSX contains Pset groups.
- [ ] Editable columns are visually highlighted.
- [ ] Read-only columns are visually distinct.
- [ ] Source IFC is not modified by export.
- [ ] Export report/log is clear.

## 7. Excel import

- [ ] Import finds sheet by `STEP ID`, not fixed index only.
- [ ] Import matches rows by `STEP ID`.
- [ ] Reordered rows import correctly.
- [ ] Missing `STEP ID` rows are skipped and reported.
- [ ] Unknown `STEP ID` rows are skipped and reported.
- [ ] Duplicate `STEP ID` rows reject the workbook before import.
- [ ] Duplicate normalized headers reject the workbook before import.
- [ ] Read-only column edits are ignored.
- [ ] Blank cells mean no change.
- [ ] `<CLEAR>` clears only supported fields and is reported.
- [ ] Blank cell does not change existing IFC value.
- [ ] `<CLEAR>` clears existing IFC value.
- [ ] Read-only edits are ignored.
- [ ] Unknown `STEP ID` is skipped and reported.
- [ ] Existing boolean/logical values preserve their IFC type; invalid values are skipped and reported.
- [ ] Existing numeric/measure values preserve type and unit; invalid values are skipped and reported.
- [ ] Workbook source fingerprint, STEP ID, GlobalId, and IFC class conflicts are detected before mutation.
- [ ] Formula cells in editable columns are rejected or handled by an explicit documented policy.
- [ ] Failed import leaves Source IFC and any existing Output IFC unchanged.
- [ ] Existing editable values are updated correctly.
- [ ] Missing Psets/properties behavior matches the documented contract and is reported.
- [ ] Output IFC is written to a different path than Source IFC.
- [ ] Import summary/report is shown in UI or log.

## 8. Viewer loading

- [ ] Viewer tab opens without white screen on normal model.
- [ ] Viewer startup retries renderer creation before surfacing error.
- [ ] Model loads in embedded viewer.
- [x] Stale snapshot cache is ignored after a snapshot schema bump or source-file change.
- [ ] Structure tree loads in the background.
- [ ] Structure tree stays visible after loading a new IFC model.
- [ ] UI remains responsive while structure loads.
- [ ] `Viewer Controls` are collapsed by default.
- [ ] Bottom log is collapsed/hidden by default.
- [ ] Fit / Reset / Top / Iso / Axo / Front / Back / Left / Right work if still present.

## 9. Viewer selection

- [ ] Click in viewer selects element.
- [ ] Viewer-origin selection updates Details.
- [ ] Viewer-origin selection updates active tree row.
- [ ] Selection does not disappear after delayed tree expansion.
- [ ] Tree row click selects active element.
- [ ] Tree-origin selection is sent silently to viewer.
- [ ] Tree-origin selection does not trigger selection feedback loop.
- [ ] After tree click, focus returns to viewport for wheel zoom.
- [ ] Viewer selection stays visible after 1 second.
- [ ] Checkbox selection updates multi-selection basket.
- [ ] Checkbox selection does not change active Details row.
- [ ] Storey shows an `Assemblies` group when assemblies exist.
- [ ] Assembly rows expand to show real child elements.
- [ ] Clicking an assembly selects all child elements.
- [ ] Clicking a child element inside an assembly selects only that child.
- [ ] Clicking a child element inside an assembly highlights only that child in the viewer.
- [ ] Hide element hides only the active element.
- [ ] Isolate element shows only the active element.
- [ ] Hide assembly hides all assembly child elements.
- [ ] Isolate assembly shows only all assembly child elements.
- [ ] Hide storey hides all elements in the storey.
- [ ] Isolate storey shows only all elements in the storey.
- [ ] Show All restores visibility for the whole model.
- [ ] Element / Assembly selection mode works.
- [ ] Double-click zooms to row/selection.
- [ ] Zoom-to-selection fallback chain works on single selection.
- [ ] Zoom-to-selection fallback chain works on multi-selection.

## 10. Viewer properties

- [ ] Basic selection fields appear: Name, Tag, Description, ObjectType where available.
- [ ] Pset properties appear for selected elements.
- [ ] Pset data is resolved through `IfcRelationsIndexer`.
- [ ] Repeated selection uses cache and remains responsive.
- [ ] Elements without Psets do not crash Details panel.

## 11. Large model checks

Use at least one large real model. The 100k/500k/1M performance budgets and measurement plan are defined in `docs/audit/LARGE_IFC_PERFORMANCE_AUDIT.md`; they are targets, not confirmed current capacity.

- [ ] Structure tree does not freeze UI for unacceptable time.
- [ ] Selection remains responsive after metadata cache warms up.
- [ ] Zoom to selection works or fails gracefully.
- [ ] Processing report remains readable.
- [ ] Memory usage is acceptable for target machines.

## 11.1 IFC preservation checks

- [ ] **GAP:** Type assignments remain unless an explicitly enabled destructive policy removes them.
- [ ] **GAP:** Material associations remain unless an explicitly enabled destructive policy removes them.
- [ ] **GAP:** Presentation layers remain unless an explicitly enabled destructive policy removes them.
- [ ] **GAP:** Custom and unsupported entities/attributes survive a no-op round-trip.
- [ ] **GAP:** Equivalent IFC2x3 and IFC4 fixtures preserve identity, values, units, and relationships.
- [ ] **GAP:** Validation produces deterministic results and does not mutate the model.

## 12. Portable build

- [ ] `build_portable.ps1 -Clean` completes.
- [ ] Portable folder is created.
- [ ] EXE launches on target machine.
- [ ] `assets/` are included.
- [ ] `scripts/` are included.
- [ ] `source/` and `output/` folders are included if required.
- [ ] `spatial_templates.json` is included.
- [ ] Documentation is included.
- [ ] Excel export works from portable build.
- [ ] Excel import works from portable build.
- [ ] Viewer works from portable build.

## 13. Trimble Connect validation

- [ ] Processed IFC opens in Trimble Connect.
- [ ] Spatial structure is readable.
- [ ] Storeys are correct.
- [ ] Removed Psets are not visible.
- [ ] Required visible Psets remain visible.
- [ ] Model geometry remains usable.
- [ ] No critical upload/import errors are observed.
