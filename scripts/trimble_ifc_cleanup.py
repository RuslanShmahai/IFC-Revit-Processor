from __future__ import annotations

import argparse
import re
from pathlib import Path


ENTITY_RE = re.compile(r"^#(\d+)=(\w+)\((.*)\);")
REF_RE = re.compile(r"#(\d+)")


def collect_removable_entities(path: Path) -> tuple[set[int], dict[str, int]]:
    entity_types: dict[int, str] = {}
    refs_by_entity: dict[int, list[int]] = {}

    with path.open("r", encoding="utf-8", errors="replace") as source:
        for line in source:
            match = ENTITY_RE.match(line.strip())
            if not match:
                continue

            entity_id = int(match.group(1))
            entity_type = match.group(2)
            args = match.group(3)
            entity_types[entity_id] = entity_type
            refs_by_entity[entity_id] = [int(ref) for ref in REF_RE.findall(args)]

    groups = {entity_id for entity_id, typ in entity_types.items() if typ == "IFCGROUP"}
    group_assignments = {
        entity_id
        for entity_id, typ in entity_types.items()
        if typ == "IFCRELASSIGNSTOGROUP"
    }

    unsafe_groups: set[int] = set()
    for entity_id, refs in refs_by_entity.items():
        if entity_id in group_assignments:
            continue

        for ref in refs:
            if ref in groups:
                unsafe_groups.add(ref)

    if unsafe_groups:
        preview = ", ".join(f"#{entity_id}" for entity_id in unsafe_groups[:10])
        raise RuntimeError(
            "Some IFCGROUP entities are referenced outside IFCRELASSIGNSTOGROUP: "
            f"{preview}"
        )

    removable = groups | group_assignments
    stats = {
        "ifc_groups": len(groups),
        "group_assignments": len(group_assignments),
        "removed_total": len(removable),
    }
    return removable, stats


def cleanup_for_trimble(source_path: Path, output_path: Path) -> dict[str, int]:
    removable, stats = collect_removable_entities(source_path)

    removed = 0
    with source_path.open("r", encoding="utf-8", errors="replace") as source:
        with output_path.open("w", encoding="utf-8", newline="") as target:
            for line in source:
                match = ENTITY_RE.match(line.strip())
                if match and int(match.group(1)) in removable:
                    removed += 1
                    continue
                target.write(line)

    stats["removed_lines"] = removed
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Remove Revit-exported IFCGROUP rebar groups that Trimble Connect "
            "shows as repeated top-level items, while preserving spatial storeys."
        )
    )
    parser.add_argument("source", type=Path, help="Source IFC file")
    parser.add_argument(
        "output",
        type=Path,
        nargs="?",
        help="Output IFC file. Defaults to '<source stem>_trimble_levels.ifc'.",
    )
    args = parser.parse_args()

    source = args.source.resolve()
    output = args.output
    if output is None:
        output = source.with_name(f"{source.stem}_trimble_levels.ifc")
    else:
        output = output.resolve()

    if source == output:
        raise SystemExit("Output path must differ from source path.")

    stats = cleanup_for_trimble(source, output)
    print(f"Created: {output}")
    for key, value in stats.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
