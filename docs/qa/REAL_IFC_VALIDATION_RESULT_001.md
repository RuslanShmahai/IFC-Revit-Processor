# Real IFC Validation Result 001

## 1. Model Info
- Project / model name: Кіпр 1_КР_Р_190626
- Source IFC path: D:\CODEX-IFC\source\Кіпр 1_КР_Р_190626.ifc
- Output IFC path: D:\CODEX-IFC\output\_codex_real_validation_001\real_validated.ifc
- IFC schema if known: IFC4
- File size: 177597720
- Discipline / model type: production IFC model from source folder
- Revit / exporter version if known: VERIFY

## 2. Processing Setup
- Selected script: D:\CODEX-IFC\process_ifc.py
- Enabled processing steps: remove_groups, reassign_storeys, rename_spatial, filter_pset_relations, filter_pset_properties, create_assemblies, fix_invalid_input_names, remove_duplicate_assemblies, hide_internal_psets, normalize_pset_common, fill_object_type, fill_product_name, apply_catalog, fill_boolean_false, remove_empty_properties, hide_trimble_extra_groups
- Disabled processing steps: none selected for this run
- Pset visibility settings: default worker configuration
- Spatial source used: VERIFY
- Manual Project override: none
- Manual Site override: none
- Manual Building override: none

## 3. Expected Output Files
- Output IFC exists: True
- output.report.txt exists: True
- output.report.json exists: True
- output.report.md exists: True

## 4. Report Checks
- JSON parses successfully: True
- errors list: []
- enabled_steps count: 16
- step_stats count: 16
- validation_messages: 14
- total_seconds: 59.08184350000374
- Warnings / issues: none recorded in structured report

## 5. IFC Content Checks
- Opens in viewer: VERIFY
- Opens in Trimble Connect: VERIFY
- Spatial hierarchy is readable: VERIFY
- Storeys are correct: VERIFY
- Elements are assigned to expected storeys: VERIFY
- Unwanted IFCGROUP / IFCRELASSIGNSTOGROUP removed: VERIFY
- Required Psets remain: VERIFY
- Unwanted Psets removed: VERIFY
- Geometry remains usable: VERIFY

## 6. Excel Roundtrip Optional Checks
- Export XLSX works: VERIFY
- STEP ID exists: VERIFY
- Editable columns are present: VERIFY
- Import edited test value works: VERIFY
- Blank cells preserve values: VERIFY

## 7. Result
- Result: PASS WITH ISSUES
- Blocker list: none for report generation; manual viewer / Trimble Connect checks not performed
- Non-blocking issues: IFC content validation and Excel roundtrip were not manually exercised in this run
- Next action: validate this production IFC in the app viewer and Trimble Connect, then complete Excel roundtrip spot checks

## 8. Notes
- This result file records the first real IFC validation pass for report generation only.
- No results are invented; unperformed checks are marked VERIFY.
- Report JSON fields present: ['enabled_steps', 'errors', 'output_ifc', 'selected_script', 'source_ifc', 'step_stats', 'total_seconds', 'validation_messages']
