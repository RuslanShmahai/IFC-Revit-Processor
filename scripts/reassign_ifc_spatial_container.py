from __future__ import annotations

import argparse
import re
from collections import defaultdict
from pathlib import Path


ENTITY_RE = re.compile(r"^#(\d+)=(\w+)\((.*)\);")
REF_RE = re.compile(r"#(\d+)")
STRING_RE = re.compile(r"'((?:[^']|'')*)'")


def entity_name(entity_type: str, args: str) -> str | None:
    strings = STRING_RE.findall(args)
    if entity_type == "IFCBUILDINGSTOREY" and len(strings) >= 2:
        return strings[1]
    if strings:
        return strings[0]
    return None


def resolve_storey(value: str, storey_by_name: dict[str, int]) -> int | None:
    if value in storey_by_name:
        return storey_by_name[value]

    for name, entity_id in storey_by_name.items():
        if value.startswith("First floor") and name.startswith("First floor"):
            return entity_id
        if value.startswith("Ground floor") and name.startswith("Ground floor"):
            return entity_id

    return None


def parse_ifc(path: Path) -> tuple[
    dict[int, str],
    dict[int, str],
    dict[int, list[int]],
    list[tuple[int, list[int], int]],
    dict[int, str],
]:
    entity_types: dict[int, str] = {}
    entity_args: dict[int, str] = {}
    refs_by_entity: dict[int, list[int]] = {}
    contained: list[tuple[int, list[int], int]] = []
    storeys: dict[int, str] = {}

    with path.open("r", encoding="utf-8", errors="replace") as source:
        for line in source:
            match = ENTITY_RE.match(line.strip())
            if not match:
                continue

            entity_id = int(match.group(1))
            entity_type = match.group(2)
            args = match.group(3)
            refs = [int(ref) for ref in REF_RE.findall(args)]

            entity_types[entity_id] = entity_type
            entity_args[entity_id] = args
            refs_by_entity[entity_id] = refs

            if entity_type == "IFCBUILDINGSTOREY":
                name = entity_name(entity_type, args)
                if name:
                    storeys[entity_id] = name
            elif entity_type == "IFCRELCONTAINEDINSPATIALSTRUCTURE":
                contained.append((entity_id, refs[1:-1], refs[-1]))

    return entity_types, entity_args, refs_by_entity, contained, storeys


def collect_requested_storeys(
    entity_types: dict[int, str],
    entity_args: dict[int, str],
    refs_by_entity: dict[int, list[int]],
) -> dict[int, str]:
    level_property_values: dict[int, str] = {}
    for entity_id, entity_type in entity_types.items():
        if entity_type != "IFCPROPERTYSINGLEVALUE":
            continue

        strings = STRING_RE.findall(entity_args[entity_id])
        if len(strings) >= 2 and strings[0] == "Level":
            level_property_values[entity_id] = strings[1]

    spatial_pset_values: dict[int, str] = {}
    for entity_id, entity_type in entity_types.items():
        if entity_type != "IFCPROPERTYSET":
            continue

        strings = STRING_RE.findall(entity_args[entity_id])
        if len(strings) >= 2 and strings[1] == "IfcSpatialContainer":
            values = [
                level_property_values[ref]
                for ref in refs_by_entity[entity_id]
                if ref in level_property_values
            ]
            if values:
                spatial_pset_values[entity_id] = values[0]

    requested_storeys: dict[int, str] = {}
    for entity_id, entity_type in entity_types.items():
        if entity_type != "IFCRELDEFINESBYPROPERTIES":
            continue

        refs = refs_by_entity[entity_id]
        if refs and refs[-1] in spatial_pset_values:
            for related_object in refs[1:-1]:
                requested_storeys[related_object] = spatial_pset_values[refs[-1]]

    return requested_storeys


def build_replacements(
    entity_types: dict[int, str],
    entity_args: dict[int, str],
    refs_by_entity: dict[int, list[int]],
    contained: list[tuple[int, list[int], int]],
    storeys: dict[int, str],
    use_aggregate_descendants: bool = False,
) -> tuple[dict[int, str | None], dict[str, int]]:
    storey_by_name = {name: entity_id for entity_id, name in storeys.items()}
    requested_storeys = collect_requested_storeys(entity_types, entity_args, refs_by_entity)

    aggregate_children: dict[int, list[int]] = defaultdict(list)
    for entity_id, entity_type in entity_types.items():
        if entity_type != "IFCRELAGGREGATES":
            continue

        refs = refs_by_entity[entity_id]
        if len(refs) >= 3:
            aggregate_children[refs[1]].extend(refs[2:])

    contained_objects: dict[int, int] = {}
    for _, objects, storey_id in contained:
        for object_id in objects:
            contained_objects[object_id] = storey_id

    reassigned_by_storey: dict[int, list[int]] = defaultdict(list)
    moved = 0
    moved_by_descendants = 0
    for object_id, current_storey_id in contained_objects.items():
        requested_value = requested_storeys.get(object_id)
        target_storey_id = (
            resolve_storey(requested_value, storey_by_name)
            if requested_value is not None
            else None
        )

        if target_storey_id is None and use_aggregate_descendants:
            descendant_targets: list[int] = []
            stack = list(aggregate_children.get(object_id, []))
            seen_descendants: set[int] = set()
            while stack:
                child_id = stack.pop()
                if child_id in seen_descendants:
                    continue
                seen_descendants.add(child_id)

                child_target = resolve_storey(
                    requested_storeys.get(child_id, ""), storey_by_name
                )
                if child_target is not None:
                    descendant_targets.append(child_target)
                stack.extend(aggregate_children.get(child_id, []))

            if descendant_targets:
                target_storey_id = max(
                    set(descendant_targets), key=descendant_targets.count
                )
                if target_storey_id != current_storey_id:
                    moved_by_descendants += 1

        if target_storey_id is None:
            target_storey_id = current_storey_id
        elif target_storey_id != current_storey_id:
            moved += 1

        reassigned_by_storey[target_storey_id].append(object_id)

    first_relation_by_storey: dict[int, int] = {}
    for relation_id, _, storey_id in contained:
        first_relation_by_storey.setdefault(storey_id, relation_id)

    replacements: dict[int, str | None] = {}
    for relation_id, _, storey_id in contained:
        if first_relation_by_storey[storey_id] != relation_id:
            replacements[relation_id] = None
            continue

        args = entity_args[relation_id]
        refs = refs_by_entity[relation_id]
        owner_history = refs[0]
        objects = ",".join(f"#{object_id}" for object_id in reassigned_by_storey[storey_id])
        prefix = args.split(f",#{owner_history},", 1)[0]
        replacements[relation_id] = (
            f"#{relation_id}=IFCRELCONTAINEDINSPATIALSTRUCTURE"
            f"({prefix},#{owner_history},$,$,({objects}),#{storey_id});\n"
        )

    stats = {
        "contained_objects": len(contained_objects),
        "requested_storeys": len(requested_storeys),
        "moved_objects": moved,
        "moved_by_aggregate_descendants": moved_by_descendants,
        "removed_extra_containment_relations": sum(
            1 for value in replacements.values() if value is None
        ),
    }
    return replacements, stats


def rewrite_file(source: Path, output: Path) -> dict[str, int]:
    parsed = parse_ifc(source)
    replacements, stats = build_replacements(*parsed, use_aggregate_descendants=True)

    with source.open("r", encoding="utf-8", errors="replace") as src:
        with output.open("w", encoding="utf-8", newline="") as dst:
            for line in src:
                match = ENTITY_RE.match(line.strip())
                if match:
                    entity_id = int(match.group(1))
                    if entity_id in replacements:
                        replacement = replacements[entity_id]
                        if replacement is not None:
                            dst.write(replacement)
                        continue

                dst.write(line)

    return stats


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Reassign IFC spatial containment from exported IfcSpatialContainer property sets."
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    stats = rewrite_file(args.source.resolve(), args.output.resolve())
    print(f"Created: {args.output.resolve()}")
    for key, value in stats.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
