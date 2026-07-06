# CODEX BOOTSTRAP

Read this file first before making changes to the project.

## Product positioning

REVIT-IFC Processor is an IFC cleanup and validation desktop tool for BIM coordinators working in a Revit -> IFC -> Trimble Connect workflow.

The product goal is not to become a generic BIM platform or a full IFC authoring tool. The goal is to make exported IFC files cleaner, more readable, safer to edit, and easier to validate before coordination.

Core message:

> Clean IFC. Reliable structure. Usable BIM data. Ready for coordination.

## Read order

1. `README.md` - quick project entry.
2. `CLAUDE.md` - operational rules for AI/dev-agent work.
3. `docs/TASKS.md` - current priorities.
4. `docs/FILE_MAP.md` - where code and documentation live.
5. `docs/PRD_IFC_Manager.md` - what the product must do.
6. `docs/ARCHITECTURE.md` - how the product is structured.
7. `docs/EXCEL_CONTRACT.md` - Excel export/import contract.
8. `docs/IFC_RULES.md` - IFC validation and data rules.
9. `docs/DECISIONS.md` - important technical decisions and bug notes.
10. `docs/TESTING_CHECKLIST.md` - what must be checked after changes.
11. `docs/RUNBOOK.md` - manual execution scenarios.
12. `docs/SAMPLE_DATA.md` - sample data expectations.

## Before changing code

Identify the affected area first:

- UI / Qt shell
- IFC processing pipeline
- STEP parsing
- Pset filtering
- Excel export/import
- Viewer selection/properties
- Portable build
- Documentation only

Then read the matching document:

| Task area | Read first |
|---|---|
| Product scope / MVP / roadmap | `docs/PRD_IFC_Manager.md` |
| Architecture / data flow | `docs/ARCHITECTURE.md` |
| Excel export/import | `docs/EXCEL_CONTRACT.md` |
| IFC validation / Pset rules | `docs/IFC_RULES.md` |
| Viewer selection / properties bugs | `docs/DECISIONS.md` |
| Current priorities | `docs/TASKS.md` |
| Testing after changes | `docs/TESTING_CHECKLIST.md` |
| Local run/build commands | `docs/DEV_SETUP.md` |

## Operating rules

- Do not implement `Later` roadmap items unless explicitly requested.
- Do not mix multiple major feature areas in one change unless required.
- Do not change Excel import/export without preserving the STEP ID contract.
- Do not change Excel import blank-cell behavior without tests that prove the contract.
- Do not change viewer selection behavior without reading `DECISIONS.md`.
- Do not turn optional IFC properties into global blocking requirements.
- Do not remove safeguards against viewer feedback loops.
- Do not make Source IFC and Output IFC the same path.
- Do not silently overwrite user data.
- Prefer small, isolated changes with clear manual checks.

## Current product priorities

P0 focus:

1. Stabilize one-file Revit IFC cleanup workflow.
2. Keep spatial structure correction predictable.
3. Protect Excel roundtrip by STEP ID and blank-cell semantics.
4. Keep viewer selection and Properties stable.
5. Make Pset visibility/filtering understandable.
6. Preserve Trimble Connect compatibility.

## Out of scope unless explicitly requested

- Full geometry editing.
- Full replacement of Revit, Trimble Connect, Solibri, or BIM authoring tools.
- Multi-IFC viewing as MVP.
- BCF workflow as MVP.
- Cloud/SaaS rewrite.
- Batch folder processing as first release.
- Full IFC certification engine.
