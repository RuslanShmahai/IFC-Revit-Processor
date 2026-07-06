from __future__ import annotations

import argparse
import re
from pathlib import Path


ENTITY_RE = re.compile(r"^#(\d+)=(\w+)\((.*)\);")
REF_RE = re.compile(r"#(\d+)")
STRING_RE = re.compile(r"'((?:[^']|'')*)'")


def escape_ifc_text(value: str) -> str:
    return value.replace("'", "''")


def label_for(entity_type: str, args: str) -> str | None:
    strings = STRING_RE.findall(args)
    if entity_type == "IFCPROPERTYSET" and len(strings) >= 2:
        return strings[1]
    if entity_type == "IFCPROPERTYSINGLEVALUE" and strings:
        return strings[0]
    if strings:
        return strings[0]
    return None


def product_name_for(entity_type: str, args: str) -> str | None:
    strings = STRING_RE.findall(args)
    if entity_type in {
        "IFCPROPERTYSET",
        "IFCPROPERTYSINGLEVALUE",
        "IFCRELDEFINESBYPROPERTIES",
    }:
        return None
    if len(strings) >= 2:
        return strings[1]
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


def fill_product_name(source: Path, output: Path) -> dict[str, int]:
    lines = source.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    entity_types: dict[int, str] = {}
    entity_args: dict[int, str] = {}
    refs_by_entity: dict[int, list[int]] = {}
    labels: dict[int, str] = {}
    product_names: dict[int, str] = {}
    line_by_entity: dict[int, int] = {}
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
        line_by_entity[entity_id] = index
        label = label_for(entity_type, args)
        if label is not None:
            labels[entity_id] = label
        product_name = product_name_for(entity_type, args)
        if product_name:
            product_names[entity_id] = product_name

    pset_related_objects: dict[int, list[int]] = {}
    for entity_id, entity_type in entity_types.items():
        if entity_type != "IFCRELDEFINESBYPROPERTIES":
            continue
        refs = refs_by_entity[entity_id]
        if refs:
            pset_related_objects.setdefault(refs[-1], []).extend(refs[1:-1])

    next_entity_id = max_entity_id + 1
    new_lines: list[str] = []
    updated_psets = 0
    added_product_names = 0

    for pset_id, entity_type in entity_types.items():
        if entity_type != "IFCPROPERTYSET":
            continue
        if labels.get(pset_id) != "Manufacturer Information Properties":
            continue

        property_refs = [
            ref
            for ref in refs_by_entity[pset_id]
            if entity_types.get(ref) == "IFCPROPERTYSINGLEVALUE"
        ]
        existing_names = {labels.get(ref) for ref in property_refs}
        if "ProductName" in existing_names:
            continue

        related_names = [
            product_names[obj]
            for obj in pset_related_objects.get(pset_id, [])
            if obj in product_names
        ]
        product_name = next((name for name in related_names if name), None)
        if not product_name:
            continue

        new_prop_id = next_entity_id
        next_entity_id += 1
        new_lines.append(
            f"#{new_prop_id}=IFCPROPERTYSINGLEVALUE('ProductName',$,"
            f"IFCTEXT('{escape_ifc_text(product_name)}'),$);\n"
        )
        property_refs.append(new_prop_id)

        new_args = rewrite_pset_args(entity_args[pset_id], property_refs)
        lines[line_by_entity[pset_id]] = f"#{pset_id}=IFCPROPERTYSET({new_args});\n"
        updated_psets += 1
        added_product_names += 1

    endsec_indexes = [
        index for index, line in enumerate(lines) if line.strip() == "ENDSEC;"
    ]
    insert_index = endsec_indexes[-1] if endsec_indexes else len(lines)
    lines[insert_index:insert_index] = new_lines
    output.write_text("".join(lines), encoding="utf-8", newline="")

    return {
        "updated_manufacturer_info_psets": updated_psets,
        "added_product_name_properties": added_product_names,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fill Manufacturer Information Properties.ProductName from IFC product Name."
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    stats = fill_product_name(args.source.resolve(), args.output.resolve())
    print(f"Created: {args.output.resolve()}")
    for key, value in stats.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
