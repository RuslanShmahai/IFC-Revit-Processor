# IFC Rules

## 1. Purpose

This document defines what REVIT-IFC Processor treats as a correct or acceptable IFC for the current product workflow.

These rules are not a full replacement for the official IFC specification. They are practical validation and cleanup rules for Revit IFC files prepared for coordination, especially in Trimble Connect workflows.

## 2. Validation severity

| Severity | Meaning | Blocks processing? |
|---|---|---:|
| `ERROR` | The model/data is structurally unsafe or cannot be processed reliably. | Usually yes |
| `WARNING` | The model can be processed, but the issue may reduce coordination/data quality. | No |
| `INFO` | Useful note for QA. | No |
| `IGNORE` | Not validated automatically. | No |

## 3. Global IFC rules

Applicable to relevant physical elements unless noted otherwise.

| Rule | Severity | Auto-fix | Notes |
|---|---:|---:|---|
| Entity has valid STEP ID | ERROR | No | Required for processing and Excel roundtrip. |
| Element has IFC class | ERROR | No | Actual class must be exported. |
| Element has stable identity where available | WARNING | No | Usually `GlobalId`. |
| Element is assigned to spatial structure where applicable | ERROR/WARNING | Possible | Can be fixed from `Level` or `IfcSpatialContainer.Level`. |
| Element has useful `Name` or generated fallback | WARNING | Possible | Depends on project rules. |
| Element has useful `ObjectType` | WARNING | Possible | Can be filled from available data. |
| Empty property values are removed or reported | INFO/WARNING | Yes | Depends on processing step. |
| Invalid input names are normalized | WARNING | Yes | Required for cleaner output. |
| Duplicate Revit assemblies are removed | WARNING | Yes | Project-specific behavior should be reported. |

## 4. Spatial structure rules

Expected coordination structure:

```text
IfcProject
  -> IfcSite
    -> IfcBuilding
      -> IfcBuildingStorey
        -> Elements
```

| Rule | Severity | Auto-fix | Notes |
|---|---:|---:|---|
| Model has `IFCPROJECT` | ERROR | No | Required root. |
| Model has `IFCSITE` | WARNING | Possible | May be renamed or created only if supported. |
| Model has `IFCBUILDING` | WARNING | Possible | Required for readable hierarchy. |
| Model has `IFCBUILDINGSTOREY` entities | WARNING | Possible | Storey reassignment depends on storey names. |
| Elements are contained by `IFCRELCONTAINEDINSPATIALSTRUCTURE` | ERROR/WARNING | Possible | Required for coordination structure. |
| Project / Site / Building names can be overridden | INFO | Yes | User-controlled fields. |

## 5. Pset rules

Pset validation must distinguish between required, recommended and optional properties. Do not treat every property from a generic table as mandatory for every IFC class.

| Rule | Severity | Auto-fix | Notes |
|---|---:|---:|---|
| Critical Psets required by pipeline are protected | ERROR | UI block | User should not disable them accidentally. |
| Non-allowed Pset relations can be removed | INFO | Yes | Based on visibility settings. |
| Parameters inside allowed Psets can be filtered | INFO | Yes | Based on visibility settings. |
| Missing optional Psets are not errors | INFO | No | Many Psets depend on class/export setup. |
| Missing required class-specific Psets may be warnings/errors | WARNING/ERROR | No | Must be defined by class/profile. |

## 6. Class-based rule examples

These are initial practical rules, not complete IFC schema validation.

### 6.1 IfcWall

Recommended required fields for coordination:

| Field | Severity | Notes |
|---|---:|---|
| `Name` | WARNING | Should identify type/purpose. |
| `ObjectType` | WARNING | Example: external wall, partition. |
| `Tag` | INFO/WARNING | Depends on project delivery rules. |
| `Pset_WallCommon.IsExternal` | WARNING | Important for architecture/envelope. |
| `Pset_WallCommon.LoadBearing` | WARNING | Important for coordination/structural intent. |
| `Pset_WallCommon.FireRating` | INFO/WARNING | Project dependent. |
| `Qto_WallBaseQuantities.NetVolume` | INFO/WARNING | Depends on Revit export setup. |
| `Qto_WallBaseQuantities.GrossSideArea` | INFO | Quantity workflow dependent. |

### 6.2 IfcBeam

| Field | Severity | Notes |
|---|---:|---|
| `Name` | WARNING | Should be readable. |
| `ObjectType` | WARNING | Beam type/purpose. |
| `Tag` | INFO/WARNING | Depends on project delivery. |
| `Pset_BeamCommon.LoadBearing` | WARNING | Usually important. |
| `Pset_BeamCommon.FireRating` | INFO/WARNING | Project dependent. |
| `Qto_BeamBaseQuantities.Length` | INFO/WARNING | Quantity workflow dependent. |

### 6.3 IfcColumn

| Field | Severity | Notes |
|---|---:|---|
| `Name` | WARNING | Should be readable. |
| `ObjectType` | WARNING | Column type/purpose. |
| `Tag` | INFO/WARNING | Depends on drawings/model rules. |
| `Pset_ColumnCommon.LoadBearing` | WARNING | Usually important. |
| `Pset_ColumnCommon.FireRating` | INFO/WARNING | Project dependent. |
| `Qto_ColumnBaseQuantities.NetVolume` | INFO/WARNING | Quantity workflow dependent. |

### 6.4 IfcSlab

| Field | Severity | Notes |
|---|---:|---|
| `Name` | WARNING | Should identify slab/floor/roof type. |
| `ObjectType` | WARNING | Floor slab, roof slab, landing, etc. |
| `Pset_SlabCommon.IsExternal` | INFO/WARNING | Depends on model type. |
| `Pset_SlabCommon.LoadBearing` | WARNING | Important for structural coordination. |
| `Qto_SlabBaseQuantities.NetVolume` | INFO/WARNING | Quantity workflow dependent. |

### 6.5 IfcDoor / IfcWindow

| Field | Severity | Notes |
|---|---:|---|
| `Name` | WARNING | Should be readable. |
| `ObjectType` | WARNING | Type/purpose. |
| `Tag` | WARNING | Often important for schedules. |
| `OverallHeight` | INFO/WARNING | Depends on export and schedule needs. |
| `OverallWidth` | INFO/WARNING | Depends on export and schedule needs. |
| Manufacturer/Product data | INFO | Usually recommended, not globally mandatory. |

### 6.6 IfcReinforcingBar

| Field | Severity | Notes |
|---|---:|---|
| `RebarScheduleNumber` | WARNING | Exported through `General Attributes`; used to keep schedule identity readable. |
| `Pset_Common.RebarLength` | WARNING | Useful for bar layout and coordination. |
| `Pset_Common.RebarDiameter` | WARNING | Useful for bar size identification. |
| `Qto_BaseQuantities.RebarWeight` | INFO/WARNING | Useful quantity for takeoff and schedules. |
| `Qto_BaseQuantities.RebarWeightPerMeter` | INFO/WARNING | Uses the workbook field name as implemented. |

`RebarWeight` is derived as `RebarLength / 1000 * RebarWeightPerMeter`; `RebarLength` itself stays stored in millimeters.

## 7. Manufacturer information rules

Manufacturer data is useful but not globally mandatory for every element.

| Field | Severity | Notes |
|---|---:|---|
| `Manufacturer` | INFO | Required only if project/product delivery requires it. |
| `ProductName` | INFO/WARNING | Can be filled from available product/type data. |
| `ReferenceLink` | INFO | Optional. |
| `Article` | INFO | Optional. |
| `Description` | INFO | Optional or recommended depending on workflow. |

## 8. Quantity rules

Quantity data depends strongly on IFC class, Revit export setup and quantity workflow.

Do not globally require all quantities for all elements.

Examples:

- `NetVolume` and `GrossVolume` may be useful for material estimation.
- `Length`, `Width`, `Height` are class-dependent.
- `Perimeter` is not available or meaningful for all classes.
- `GrossWeight` and `NetWeight` are often absent and should not be treated as universal errors.

Recommended severity for missing QTO fields in MVP:

```text
WARNING or INFO, not ERROR
```

## 9. Placement and alignment rules

| Rule | Severity | Auto-fix | Notes |
|---|---:|---:|---|
| Element has valid placement data | WARNING/ERROR | No | Depends on whether geometry/viewer can load. |
| Elements are visually aligned without gaps/overlaps | IGNORE | No | Requires geometric/model QA outside current MVP. |
| Coordinate system is suitable for coordination | WARNING | No | Can be reported, not fully fixed in MVP. |

## 10. Validation profile direction

Future profiles should be separated by:

- discipline: `AR`, `KR`, `GP`, later MEP;
- model purpose: coordination, QTO, client delivery;
- project/customer rules;
- target platform requirements.

Do not hard-code one universal Required Attributes table as strict validation for all IFC classes.
