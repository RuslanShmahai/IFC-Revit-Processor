from __future__ import annotations

import argparse
import re
from collections import defaultdict
from pathlib import Path


ENTITY_RE = re.compile(r"^#(\d+)=(\w+)\((.*)\);")
REF_RE = re.compile(r"#(\d+)")
STRING_RE = re.compile(r"'((?:[^']|'')*)'")

PSET_COMMON_RULE_PROPERTIES = [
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
]


def entity_label(entity_type: str, args: str) -> str | None:
    strings = STRING_RE.findall(args)
    if entity_type == "IFCPROPERTYSET" and len(strings) >= 2:
        return strings[1]
    if strings:
        return strings[0]
    return None


def parse_ifc(path: Path):
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    entity_types: dict[int, str] = {}
    entity_args: dict[int, str] = {}
    refs_by_entity: dict[int, list[int]] = {}
    labels: dict[int, str] = {}
    entity_line_index: dict[int, int] = {}
    max_entity_id = 0

    for index, line in enumerate(lines):
        match = ENTITY_RE.match(line.strip())
        if not match:
            continue

        entity_id = int(match.group(1))
        entity_type = match.group(2)
        args = match.group(3)

        max_entity_id = max(max_entity_id, entity_id)
        entity_types[entity_id] = entity_type
        entity_args[entity_id] = args
        refs_by_entity[entity_id] = [int(ref) for ref in REF_RE.findall(args)]
        entity_line_index[entity_id] = index

        label = entity_label(entity_type, args)
        if label is not None:
            labels[entity_id] = label

    return lines, entity_types, entity_args, refs_by_entity, labels, entity_line_index, max_entity_id


def build_object_property_index(
    entity_types: dict[int, str],
    refs_by_entity: dict[int, list[int]],
    labels: dict[int, str],
) -> tuple[dict[int, dict[str, int]], dict[int, list[int]]]:
    pset_property_by_name: dict[int, dict[str, int]] = {}
    for entity_id, entity_type in entity_types.items():
        if entity_type != "IFCPROPERTYSET":
            continue

        properties: dict[str, int] = {}
        for ref in refs_by_entity[entity_id]:
            if entity_types.get(ref) != "IFCPROPERTYSINGLEVALUE":
                continue
            prop_name = labels.get(ref)
            if prop_name and prop_name not in properties:
                properties[prop_name] = ref
        pset_property_by_name[entity_id] = properties

    object_property_by_name: dict[int, dict[str, int]] = defaultdict(dict)
    pset_related_objects: dict[int, list[int]] = defaultdict(list)

    for entity_id, entity_type in entity_types.items():
        if entity_type != "IFCRELDEFINESBYPROPERTIES":
            continue

        refs = refs_by_entity[entity_id]
        if not refs:
            continue

        property_set_id = refs[-1]
        related_objects = refs[1:-1]
        pset_related_objects[property_set_id].extend(related_objects)

        for object_id in related_objects:
            for prop_name, prop_id in pset_property_by_name.get(property_set_id, {}).items():
                object_property_by_name[object_id].setdefault(prop_name, prop_id)

    return object_property_by_name, pset_related_objects


def rewrite_pset_args(original_args: str, new_property_refs: list[int]) -> str:
    start = original_args.rfind("(")
    end = original_args.rfind(")")
    if start == -1 or end == -1 or end < start:
        raise ValueError(f"Could not locate property list in: {original_args}")

    replacement = "(" + ",".join(f"#{ref}" for ref in new_property_refs) + ")"
    return original_args[:start] + replacement + original_args[end + 1 :]


def normalize(source: Path, output: Path) -> dict[str, int]:
    (
        lines,
        entity_types,
        entity_args,
        refs_by_entity,
        labels,
        entity_line_index,
        max_entity_id,
    ) = parse_ifc(source)

    object_property_by_name, pset_related_objects = build_object_property_index(
        entity_types, refs_by_entity, labels
    )

    pset_common_ids = [
        entity_id
        for entity_id, entity_type in entity_types.items()
        if entity_type == "IFCPROPERTYSET" and labels.get(entity_id) == "Pset_Common"
    ]

    new_lines: list[str] = []
    added_properties = 0
    reused_properties = 0
    updated_psets = 0
    next_entity_id = max_entity_id + 1

    for pset_id in pset_common_ids:
        existing_refs = [
            ref
            for ref in refs_by_entity[pset_id]
            if entity_types.get(ref) == "IFCPROPERTYSINGLEVALUE"
        ]
        existing_by_name = {
            labels[ref]: ref
            for ref in existing_refs
            if labels.get(ref) in PSET_COMMON_RULE_PROPERTIES
        }

        related_objects = pset_related_objects.get(pset_id, [])
        fallback_by_name: dict[str, int] = {}
        for object_id in related_objects:
            for prop_name, prop_id in object_property_by_name.get(object_id, {}).items():
                if prop_name in PSET_COMMON_RULE_PROPERTIES:
                    fallback_by_name.setdefault(prop_name, prop_id)

        ordered_refs: list[int] = []
        for prop_name in PSET_COMMON_RULE_PROPERTIES:
            if prop_name in existing_by_name:
                ordered_refs.append(existing_by_name[prop_name])
                continue

            if prop_name in fallback_by_name:
                ordered_refs.append(fallback_by_name[prop_name])
                reused_properties += 1
                continue

            ordered_refs.append(next_entity_id)
            new_lines.append(
                f"#{next_entity_id}=IFCPROPERTYSINGLEVALUE('{prop_name}',$,$,$);\n"
            )
            next_entity_id += 1
            added_properties += 1

        old_ref_tuple = tuple(existing_refs)
        new_ref_tuple = tuple(ordered_refs)
        if old_ref_tuple != new_ref_tuple:
            updated_psets += 1
            args = rewrite_pset_args(entity_args[pset_id], ordered_refs)
            lines[entity_line_index[pset_id]] = f"#{pset_id}=IFCPROPERTYSET({args});\n"

    endsec_indexes = [
        index for index, line in enumerate(lines) if line.strip() == "ENDSEC;"
    ]
    insert_index = endsec_indexes[-1] if endsec_indexes else len(lines)
    lines[insert_index:insert_index] = new_lines

    output.write_text("".join(lines), encoding="utf-8", newline="")

    return {
        "pset_common_sets": len(pset_common_ids),
        "updated_psets": updated_psets,
        "reused_existing_properties": reused_properties,
        "added_blank_properties": added_properties,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Normalize Pset_Common property membership to match IFC rules."
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    stats = normalize(args.source.resolve(), args.output.resolve())
    print(f"Created: {args.output.resolve()}")
    for key, value in stats.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
