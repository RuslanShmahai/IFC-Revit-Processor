from __future__ import annotations

import argparse
import re
from pathlib import Path


ENTITY_RE = re.compile(r"^#(\d+)=(\w+)\((.*)\);")
REF_RE = re.compile(r"#(\d+)")
STRING_RE = re.compile(r"'((?:[^']|'')*)'")

GENERAL_ORDER = ["IFC Class", "Name", "Description", "ObjectType", "Tag"]


def escape(value: str) -> str:
    return value.replace("'", "''")


def label_for(entity_type: str, args: str) -> str | None:
    ss = STRING_RE.findall(args)
    if entity_type == "IFCPROPERTYSET" and len(ss) >= 2:
        return ss[1]
    if entity_type == "IFCPROPERTYSINGLEVALUE" and ss:
        return ss[0]
    if ss:
        return ss[0]
    return None


def string_value_for_property(args: str) -> str:
    ss = STRING_RE.findall(args)
    return ss[1] if len(ss) >= 2 else ""


def object_type_for(entity_type: str, args: str) -> str | None:
    if entity_type in {
        "IFCPROPERTYSET",
        "IFCPROPERTYSINGLEVALUE",
        "IFCRELDEFINESBYPROPERTIES",
    }:
        return None
    ss = STRING_RE.findall(args)
    # For IfcRoot products: GlobalId, Name, Description?, ObjectType, Tag...
    if len(ss) >= 3 and ss[2]:
        return ss[2]
    if len(ss) >= 2 and ss[1]:
        return ss[1]
    return None


def rewrite_pset_args(args: str, prop_refs: list[int]) -> str:
    start = args.rfind("(")
    end = args.rfind(")")
    if start == -1 or end == -1 or end < start:
        raise ValueError(f"Could not locate property list in: {args}")
    return args[:start] + "(" + ",".join(f"#{ref}" for ref in prop_refs) + ")" + args[end + 1 :]


def fill_object_type(source: Path, output: Path) -> dict[str, int]:
    lines = source.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    types: dict[int, str] = {}
    args_by_id: dict[int, str] = {}
    refs_by_id: dict[int, list[int]] = {}
    labels: dict[int, str] = {}
    values: dict[int, str] = {}
    line_by_id: dict[int, int] = {}
    object_types: dict[int, str] = {}
    max_id = 0

    for index, line in enumerate(lines):
        match = ENTITY_RE.match(line.strip())
        if not match:
            continue
        eid = int(match.group(1))
        typ = match.group(2)
        args = match.group(3)
        max_id = max(max_id, eid)
        types[eid] = typ
        args_by_id[eid] = args
        refs_by_id[eid] = [int(ref) for ref in REF_RE.findall(args)]
        labels[eid] = label_for(typ, args) or ""
        if typ == "IFCPROPERTYSINGLEVALUE":
            values[eid] = string_value_for_property(args)
        line_by_id[eid] = index
        obj_type = object_type_for(typ, args)
        if obj_type:
            object_types[eid] = obj_type

    pset_related_objects: dict[int, list[int]] = {}
    for eid, typ in types.items():
        if typ != "IFCRELDEFINESBYPROPERTIES":
            continue
        refs = refs_by_id[eid]
        if refs:
            pset_related_objects.setdefault(refs[-1], []).extend(refs[1:-1])

    next_id = max_id + 1
    new_lines: list[str] = []
    updated_psets = 0
    added_object_type = 0
    updated_existing_object_type = 0

    for pset_id, typ in types.items():
        if typ != "IFCPROPERTYSET" or labels.get(pset_id) != "General Attributes":
            continue

        prop_refs = [
            ref
            for ref in refs_by_id[pset_id]
            if types.get(ref) == "IFCPROPERTYSINGLEVALUE"
        ]
        prop_by_name = {labels.get(ref): ref for ref in prop_refs if labels.get(ref)}

        related_object_type = next(
            (
                object_types[obj]
                for obj in pset_related_objects.get(pset_id, [])
                if object_types.get(obj)
            ),
            "",
        )

        if "ObjectType" in prop_by_name:
            prop_id = prop_by_name["ObjectType"]
            if not values.get(prop_id) and related_object_type:
                lines[line_by_id[prop_id]] = (
                    f"#{prop_id}=IFCPROPERTYSINGLEVALUE('ObjectType',$,"
                    f"IFCTEXT('{escape(related_object_type)}'),$);\n"
                )
                updated_existing_object_type += 1
        elif related_object_type:
            prop_id = next_id
            next_id += 1
            new_lines.append(
                f"#{prop_id}=IFCPROPERTYSINGLEVALUE('ObjectType',$,"
                f"IFCTEXT('{escape(related_object_type)}'),$);\n"
            )
            prop_by_name["ObjectType"] = prop_id
            added_object_type += 1

        ordered = [prop_by_name[name] for name in GENERAL_ORDER if name in prop_by_name]
        if tuple(ordered) != tuple(prop_refs):
            lines[line_by_id[pset_id]] = (
                f"#{pset_id}=IFCPROPERTYSET({rewrite_pset_args(args_by_id[pset_id], ordered)});\n"
            )
            updated_psets += 1

    endsec_indexes = [index for index, line in enumerate(lines) if line.strip() == "ENDSEC;"]
    insert_at = endsec_indexes[-1] if endsec_indexes else len(lines)
    lines[insert_at:insert_at] = new_lines
    output.write_text("".join(lines), encoding="utf-8", newline="")

    return {
        "updated_general_attribute_psets": updated_psets,
        "added_object_type_properties": added_object_type,
        "updated_existing_empty_object_type_properties": updated_existing_object_type,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Fill General Attributes.ObjectType.")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stats = fill_object_type(args.source.resolve(), args.output.resolve())
    print(f"Created: {args.output.resolve()}")
    for key, value in stats.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
