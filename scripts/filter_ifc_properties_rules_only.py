from __future__ import annotations

import argparse
import re
from pathlib import Path


ENTITY_RE = re.compile(r"^#(\d+)=(\w+)\((.*)\);")
REF_RE = re.compile(r"#(\d+)")
STRING_RE = re.compile(r"'((?:[^']|'')*)'")

ALLOWED_PSET_PROPERTIES = {
    "General Attributes": {"IFC Class", "Name", "Description", "ObjectType", "Tag"},
    "Pset_Common": {
        "LoadBearing",
        "OverallHeight",
        "FireRating",
        "ThermalTransmittance",
        "Reference",
        "IsExternal",
        "AcousticRating",
        "Status",
        "SurfaceSpreadOfFlame",
        "Combustible",
        "IsSprinklered",
        "IsInsulated",
        "Finish",
        "Span",
        "Slope",
    },
    "Qto_BaseQuantities": {
        "NetVolume",
        "GrossVolume",
        "Length",
        "Width",
        "Height",
        "Area",
        "CrossSectionArea",
        "Perimeter",
        "GrossFootprintArea",
        "NetFootprintArea",
        "GrossSideArea",
        "NetSideArea",
        "OuterSurfaceArea",
        "GrossWeight",
        "NetWeight",
    },
    "Manufacturer Information Properties": {
        "Manufacturer",
        "ProductName",
        "ReferenceLink",
        "Description",
        "Article",
    },
    "IfcMaterial": {"Material", "Description"},
}


def label_for(entity_type: str, args: str) -> str | None:
    strings = STRING_RE.findall(args)
    if entity_type == "IFCPROPERTYSET" and len(strings) >= 2:
        return strings[1]
    if strings:
        return strings[0]
    return None


def rewrite_pset_args(original_args: str, property_refs: list[int]) -> str:
    start = original_args.rfind("(")
    end = original_args.rfind(")")
    if start == -1 or end == -1 or end < start:
        raise ValueError(f"Could not locate property list in: {original_args}")
    return (
        original_args[:start]
        + "("
        + ",".join(f"#{ref}" for ref in property_refs)
        + ")"
        + original_args[end + 1 :]
    )


def filter_properties(source: Path, output: Path) -> dict[str, int]:
    lines = source.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)

    entity_types: dict[int, str] = {}
    entity_args: dict[int, str] = {}
    refs_by_entity: dict[int, list[int]] = {}
    labels: dict[int, str] = {}
    line_by_entity: dict[int, int] = {}

    for index, line in enumerate(lines):
        match = ENTITY_RE.match(line.strip())
        if not match:
            continue
        entity_id = int(match.group(1))
        entity_type = match.group(2)
        args = match.group(3)
        entity_types[entity_id] = entity_type
        entity_args[entity_id] = args
        refs_by_entity[entity_id] = [int(ref) for ref in REF_RE.findall(args)]
        line_by_entity[entity_id] = index
        label = label_for(entity_type, args)
        if label is not None:
            labels[entity_id] = label

    removed_relations: set[int] = set()
    kept_relations = 0
    for entity_id, entity_type in entity_types.items():
        if entity_type != "IFCRELDEFINESBYPROPERTIES":
            continue
        refs = refs_by_entity[entity_id]
        pset_id = refs[-1] if refs else None
        pset_name = labels.get(pset_id or -1, "")
        if pset_name not in ALLOWED_PSET_PROPERTIES:
            removed_relations.add(entity_id)
        else:
            kept_relations += 1

    updated_psets = 0
    removed_property_refs = 0
    emptied_allowed_psets = 0
    for entity_id, entity_type in entity_types.items():
        if entity_type != "IFCPROPERTYSET":
            continue

        pset_name = labels.get(entity_id)
        allowed_props = ALLOWED_PSET_PROPERTIES.get(pset_name or "")
        if allowed_props is None:
            continue

        original_refs = [
            ref
            for ref in refs_by_entity[entity_id]
            if entity_types.get(ref) == "IFCPROPERTYSINGLEVALUE"
        ]
        kept_refs = [ref for ref in original_refs if labels.get(ref) in allowed_props]
        removed_property_refs += len(original_refs) - len(kept_refs)
        if not kept_refs:
            emptied_allowed_psets += 1

        if tuple(original_refs) != tuple(kept_refs):
            updated_psets += 1
            new_args = rewrite_pset_args(entity_args[entity_id], kept_refs)
            lines[line_by_entity[entity_id]] = f"#{entity_id}=IFCPROPERTYSET({new_args});\n"

    with output.open("w", encoding="utf-8", newline="") as target:
        for line in lines:
            match = ENTITY_RE.match(line.strip())
            if match and int(match.group(1)) in removed_relations:
                continue
            target.write(line)

    return {
        "kept_property_relations": kept_relations,
        "removed_property_relations": len(removed_relations),
        "updated_allowed_psets": updated_psets,
        "removed_property_refs_inside_allowed_psets": removed_property_refs,
        "emptied_allowed_psets": emptied_allowed_psets,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Keep only IFC-rule property sets/properties visible via property relations."
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    stats = filter_properties(args.source.resolve(), args.output.resolve())
    print(f"Created: {args.output.resolve()}")
    for key, value in stats.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
